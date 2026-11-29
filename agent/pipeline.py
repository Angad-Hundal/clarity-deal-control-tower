"""Sequential, idempotent orchestration for the deal-control agent."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import uuid
from datetime import UTC, date, datetime

from agent.audit import append_audit
from agent.classify import classify_event
from agent.config import settings
from agent.draft import TRIGGERS, draft_record
from agent.explain import explain, template_explanation
from agent.extract import extract_rules
from agent.llm import FixtureMissing, NeedsReview, get_stats
from agent.models import Flag
from agent.risk import evaluate_deal, exposure_score, risk_score, tier_for
from db.connection import get_conn, init_db
from db.queries import load_deal_context

TERMINAL_STAGES = {"SETTLED", "ROFR_EXERCISED", "CANCELLED"}
SEVERITY = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1}


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _ensure_pipeline_tables(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS rule_source_fingerprints (issuer_id TEXT PRIMARY KEY REFERENCES issuers(issuer_id), fingerprint TEXT NOT NULL)")


def _source_fingerprint(conn, issuer_id: str) -> str:
    rows = conn.execute("SELECT doc_id,sha256 FROM issuer_documents WHERE issuer_id=? ORDER BY doc_id", (issuer_id,)).fetchall()
    material = json.dumps([tuple(row) for row in rows], separators=(",", ":"))
    return hashlib.sha256(material.encode()).hexdigest()


def _record_deal_error(conn, stats: dict, deal_id: str, exc: Exception) -> None:
    detail = {"error": f"{type(exc).__name__}: {exc}"}
    with conn:
        append_audit(conn, "agent", "DEAL_ERROR", "deal", deal_id, detail)
    stats["deal_errors"].append({"deal_id": deal_id, **detail})


def _extract_stale_rules(conn, stats: dict) -> None:
    _ensure_pipeline_tables(conn)
    issuers = conn.execute("SELECT issuer_id FROM issuers ORDER BY issuer_id").fetchall()
    for row in issuers:
        issuer_id = row["issuer_id"]
        fingerprint = _source_fingerprint(conn, issuer_id)
        previous = conn.execute("SELECT fingerprint FROM rule_source_fingerprints WHERE issuer_id=?", (issuer_id,)).fetchone()
        has_rules = conn.execute("SELECT 1 FROM issuer_rules WHERE issuer_id=? LIMIT 1", (issuer_id,)).fetchone()
        if previous and previous["fingerprint"] == fingerprint and has_rules:
            continue
        with conn:
            extracted = extract_rules(issuer_id, conn=conn)
            conn.execute("INSERT INTO rule_source_fingerprints(issuer_id,fingerprint) VALUES (?,?) ON CONFLICT(issuer_id) DO UPDATE SET fingerprint=excluded.fingerprint", (issuer_id, fingerprint))
            append_audit(conn, "agent", "RULES_EXTRACTED", "issuer", issuer_id, {"rules_id": extracted["rules_id"], "version": extracted["version"], "status": extracted["status"], "source_fingerprint": fingerprint})
        stats["rules_extracted"] += 1


def _classify_pending(conn, stats: dict) -> None:
    rows = conn.execute("SELECT e.*,d.stage FROM events e JOIN deals d USING(deal_id) WHERE e.direction='INBOUND' AND e.channel='email' AND e.classification_json IS NULL ORDER BY e.event_id").fetchall()
    for row in rows:
        event = dict(row)
        try:
            result = classify_event(event, {"stage": row["stage"], "counterparty_role": row["counterparty_role"]})
        except FixtureMissing as exc:
            result = NeedsReview(reason=str(exc))
        except Exception as exc:  # noqa: BLE001 - isolate a failed event/model call
            _record_deal_error(conn, stats, row["deal_id"], exc)
            continue
        encoded = json.dumps(result.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        with conn:
            conn.execute("UPDATE events SET classification_json=? WHERE event_id=? AND classification_json IS NULL", (encoded, row["event_id"]))
            append_audit(conn, "agent", "EVENT_CLASSIFIED", "event", row["event_id"], {"category": result.category if not isinstance(result, NeedsReview) else "NEEDS_REVIEW", "needs_human": result.needs_human if not isinstance(result, NeedsReview) else True})
        stats["events_classified"] += 1
        if isinstance(result, NeedsReview) or result.category not in {"rofr_waived", "rofr_exercised"}:
            continue
        target = "ROFR_WAIVED" if result.category == "rofr_waived" else "ROFR_EXERCISED"
        proposal_id = f"P-{row['event_id']}"
        if conn.execute("SELECT 1 FROM events WHERE event_id=?", (proposal_id,)).fetchone():
            continue
        proposal = {"proposed_transition": target, "source_event_id": row["event_id"], "awaiting_confirmation": True, "needs_human": result.needs_human}
        with conn:
            conn.execute("INSERT INTO events(event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body,classification_json) VALUES (?,?,?,'INTERNAL','system','internal',?,?,?)", (proposal_id, row["deal_id"], _utcnow(), f"Proposed transition: {target}", f"Awaiting coordinator confirmation based on {row['event_id']}.", json.dumps(proposal, sort_keys=True)))
            append_audit(conn, "agent", "TRANSITION_PROPOSED", "event", proposal_id, proposal)
        stats["transitions_proposed"] += 1


def _deal_facts(ctx, flags: list[Flag]) -> dict:
    deal = ctx.deal
    details = [flag.model_dump(mode="json") for flag in sorted(flags, key=lambda f: (-SEVERITY[f.severity], f.rule_id))]
    return {
        "deal_id": deal["deal_id"], "issuer_name": ctx.issuer.get("name"),
        "buyer_name": deal.get("buyer_name"), "seller_name": deal.get("seller_name"),
        "shares": deal.get("shares"), "price_per_share": deal.get("price_per_share"),
        "deal_value": deal.get("deal_value"), "stage": deal.get("stage"),
        "deadline": ctx.rofr_deadline.isoformat() if ctx.rofr_deadline else None,
        "closing_deadline": ctx.closing_deadline.isoformat() if ctx.closing_deadline else None,
        "missing_items": [str(x) for x in flags[0].details.get("missing_items", [])] if flags and flags[0].rule_id == "R03" else [],
        "flags": details, "fee_info_explicit": False,
    }


def run_pipeline(as_of: date, mode: str | None = None) -> dict:
    """Run the pipeline for a simulated as-of date and return printed-summary stats."""
    if mode is not None:
        if mode not in {"live", "fixture"}:
            raise ValueError("mode must be 'live' or 'fixture'")
        settings.llm_mode = mode
    started = time.perf_counter()
    get_stats(reset=True)
    run_id = str(uuid.uuid4())
    stats = {
        "run_id": run_id, "as_of": as_of.isoformat(), "deals_scanned": 0,
        "flags_raised": 0, "flags_resolved": 0, "drafts_created": 0,
        "drafts_blocked": 0, "rules_extracted": 0, "events_classified": 0,
        "transitions_proposed": 0, "deal_errors": [],
    }
    init_db(reset=False)
    conn = get_conn()
    try:
        _ensure_pipeline_tables(conn)
        with conn:
            conn.execute("INSERT INTO runs(run_id,as_of,started_at,mode) VALUES (?,?,?,?)", (run_id, as_of.isoformat(), _utcnow(), settings.llm_mode))
            append_audit(conn, "agent", "RUN_STARTED", "run", run_id, {"as_of": as_of.isoformat(), "mode": settings.llm_mode})
        _extract_stale_rules(conn, stats)
        _classify_pending(conn, stats)

        # ROFR_EXERCISED is terminal for transfer progression, but remains
        # actionable for a confirmed R12 flag and its review record.
        open_ids = [row[0] for row in conn.execute("SELECT deal_id FROM deals WHERE stage NOT IN ('SETTLED','CANCELLED') ORDER BY deal_id").fetchall()]
        contexts: dict[str, object] = {}
        evaluated: dict[str, list[Flag]] = {}
        for deal_id in open_ids:
            try:
                ctx = load_deal_context(conn, deal_id, as_of, rules_source="db")
                contexts[deal_id] = ctx
                evaluated[deal_id] = evaluate_deal(ctx)
                stats["deals_scanned"] += 1
            except Exception as exc:  # noqa: BLE001 - isolate unexpected per-deal failures so the run continues
                _record_deal_error(conn, stats, deal_id, exc)

        ranked: list[dict] = []
        max_fee = max((float(ctx.deal.get("deal_value") or 0) * settings.default_fee_rate for ctx in contexts.values()), default=0.0)
        for deal_id, ctx in contexts.items():
            try:
                flags = evaluated[deal_id]
                fee = float(ctx.deal.get("deal_value") or 0) * settings.default_fee_rate
                risk = risk_score(flags)
                exposure = exposure_score(fee, max_fee)
                priority = 0.65 * risk + 0.35 * exposure
                ranked.append({"deal_id": deal_id, "ctx": ctx, "flags": flags, "risk_score": risk, "exposure_score": exposure, "priority_score": priority, "tier": tier_for(priority, flags), "fee_at_risk": fee})
            except Exception as exc:  # noqa: BLE001 - isolate per-deal scoring failures
                _record_deal_error(conn, stats, deal_id, exc)
        ranked.sort(key=lambda item: (-item["priority_score"], item["ctx"].rofr_deadline or date.max, -float(item["ctx"].deal.get("deal_value") or 0), item["deal_id"]))
        for item in ranked:
            deal_id = item["deal_id"]
            current = {flag.rule_id: flag for flag in item["flags"]}
            with conn:
                for flag in item["flags"]:
                    old = conn.execute("SELECT status,severity,weight,details_json FROM flags WHERE deal_id=? AND rule_id=?", (deal_id, flag.rule_id)).fetchone()
                    encoded = json.dumps(flag.details, sort_keys=True, separators=(",", ":"))
                    conn.execute("INSERT INTO flags(deal_id,rule_id,severity,weight,details_json,status,first_seen,last_seen) VALUES (?,?,?,?,?,'OPEN',?,?) ON CONFLICT(deal_id,rule_id) DO UPDATE SET severity=excluded.severity,weight=excluded.weight,details_json=excluded.details_json,status='OPEN',last_seen=excluded.last_seen", (deal_id, flag.rule_id, flag.severity, flag.weight, encoded, as_of.isoformat(), as_of.isoformat()))
                    if old is None or old["status"] != "OPEN":
                        append_audit(conn, "agent", "FLAG_RAISED", "flag", f"{deal_id}:{flag.rule_id}", {"severity": flag.severity, "weight": flag.weight, "details": flag.details})
                        stats["flags_raised"] += 1
                active_rows = conn.execute("SELECT rule_id FROM flags WHERE deal_id=? AND status='OPEN'", (deal_id,)).fetchall()
                for row in active_rows:
                    if row["rule_id"] not in current:
                        conn.execute("UPDATE flags SET status='RESOLVED',last_seen=? WHERE deal_id=? AND rule_id=?", (as_of.isoformat(), deal_id, row["rule_id"]))
                        append_audit(conn, "agent", "FLAG_RESOLVED", "flag", f"{deal_id}:{row['rule_id']}", {"as_of": as_of.isoformat()})
                        stats["flags_resolved"] += 1

        explanations = {}
        for index, item in enumerate(ranked):
            try:
                facts = _deal_facts(item["ctx"], item["flags"])
                result = explain(facts, fixture_id=f"{item['deal_id']}_explanation") if index < 25 else template_explanation(facts)
            except Exception as exc:  # noqa: BLE001 - use a safe template if generation fails
                _record_deal_error(conn, stats, item["deal_id"], exc)
                facts = _deal_facts(item["ctx"], item["flags"])
                result = template_explanation(facts)
            explanations[item["deal_id"]] = result
            with conn:
                conn.execute("INSERT OR REPLACE INTO deal_scores(deal_id,run_id,as_of,risk_score,exposure_score,priority_score,tier,explanation) VALUES (?,?,?,?,?,?,?,?)", (item["deal_id"], run_id, as_of.isoformat(), item["risk_score"], item["exposure_score"], item["priority_score"], item["tier"], f"{result['explanation']} Recommended next step: {result['recommended_next_step']}"))

        for item in ranked[:25]:
            if not item["flags"]:
                continue
            try:
                best_by_recipient: dict[str, Flag] = {}
                for flag in sorted(item["flags"], key=lambda f: (-SEVERITY[f.severity], f.rule_id)):
                    trigger = TRIGGERS.get(flag.rule_id)
                    if trigger and trigger[0] not in best_by_recipient:
                        best_by_recipient[trigger[0]] = flag
                for flag in best_by_recipient.values():
                    facts = _deal_facts(item["ctx"], [flag])
                    facts["rule_id"] = flag.rule_id
                    draft = draft_record(conn, facts)
                    if draft and draft["created"]:
                        stats["drafts_created"] += 1
                        if draft["status"] == "BLOCKED":
                            stats["drafts_blocked"] += 1
            except Exception as exc:  # noqa: BLE001 - isolate draft failure to this deal
                _record_deal_error(conn, stats, item["deal_id"], exc)

        llm_after = get_stats()
        for field in ("llm_calls", "cache_hits", "fixture_hits", "input_tokens", "output_tokens", "latency_ms"):
            stats[field] = llm_after.get(field, 0)
        stats["seconds"] = round(time.perf_counter() - started, 3)
        with conn:
            conn.execute("UPDATE runs SET finished_at=?,stats_json=? WHERE run_id=?", (_utcnow(), json.dumps(stats, sort_keys=True), run_id))
            append_audit(conn, "agent", "RUN_FINISHED", "run", run_id, stats)
        return stats
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=settings.as_of_date)
    parser.add_argument("--mode", choices=("live", "fixture"), default=None)
    args = parser.parse_args()
    stats = run_pipeline(args.as_of, args.mode)
    print(json.dumps(stats, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
