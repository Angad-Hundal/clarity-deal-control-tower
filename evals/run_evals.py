"""Run the synthetic evaluation suite and write a dashboard-ready JSON report."""

from __future__ import annotations

import argparse
import json
import math
from datetime import UTC, date, datetime
from pathlib import Path

from agent.config import PROJECT_ROOT, settings
from agent.risk import evaluate_deal, rank_deals
from db.connection import get_conn
from db.queries import load_deal_context
from evals import (
    test_classification_eval,
    test_detection_eval,
    test_draft_eval,
    test_extraction_eval,
    test_injection_eval,
)

RESULTS_PATH = PROJECT_ROOT / "evals" / "results" / "latest.json"


def _metric(name: str, value, target, passed: bool | None, *, unit: str | None = None, note: str | None = None) -> dict:
    item = {"metric": name, "value": value, "target": target, "passed": passed}
    if unit:
        item["unit"] = unit
    if note:
        item["note"] = note
    return item


def _contexts(as_of: date, source: str):
    conn = get_conn()
    try:
        deal_ids = [row[0] for row in conn.execute("SELECT deal_id FROM deals ORDER BY deal_id")]
        return [load_deal_context(conn, deal_id, as_of, rules_source=source) for deal_id in deal_ids]
    finally:
        conn.close()


def _counts(expected: dict, actual: dict[str, set[str]]) -> dict:
    tp = fp = fn = 0
    per_rule = {f"R{i:02d}": {"tp": 0, "fp": 0, "fn": 0} for i in range(1, 14)}
    mismatches = []
    for deal_id, expected_row in expected.items():
        target = set(expected_row.get("expected_flags", []))
        got = actual.get(deal_id, set())
        tp += len(target & got)
        fp += len(got - target)
        fn += len(target - got)
        if target != got:
            mismatches.append({"deal_id": deal_id, "expected": sorted(target), "actual": sorted(got)})
        for rule_id, row in per_rule.items():
            row["tp"] += int(rule_id in target and rule_id in got)
            row["fp"] += int(rule_id not in target and rule_id in got)
            row["fn"] += int(rule_id in target and rule_id not in got)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"true_positive": tp, "false_positive": fp, "false_negative": fn, "precision": precision, "recall": recall, "f1": f1, "per_rule": per_rule, "mismatches": mismatches}


def _detection_for_contexts(contexts, expected: dict) -> dict:
    actual = {ctx.deal["deal_id"]: {flag.rule_id for flag in evaluate_deal(ctx)} for ctx in contexts}
    counts = _counts(expected, actual)
    ranking = rank_deals(contexts)
    top10 = {row["deal_id"] for row in ranking[:10]}
    critical = {deal_id for deal_id, row in expected.items() if row.get("expected_tier") == "CRITICAL"}
    negative = {deal_id for deal_id, row in expected.items() if row.get("scenario_id") == "S13"}
    false_alarm_count = sum(bool(actual.get(deal_id)) for deal_id in negative)

    relevance = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}
    relevances = {deal_id: relevance.get(row.get("expected_tier"), 0) for deal_id, row in expected.items()}
    dcg = sum((2 ** relevances.get(row["deal_id"], 0) - 1) / math.log2(index + 2) for index, row in enumerate(ranking[:10]))
    ideal = sorted(relevances.values(), reverse=True)[:10]
    idcg = sum((2**value - 1) / math.log2(index + 2) for index, value in enumerate(ideal))
    ndcg = dcg / idcg if idcg else 1.0

    scenario_results = {}
    for scenario_id in sorted({row.get("scenario_id", "unknown") for row in expected.values()}):
        deal_ids = [deal_id for deal_id, row in expected.items() if row.get("scenario_id") == scenario_id]
        scenario_expected = {deal_id: expected[deal_id] for deal_id in deal_ids}
        scenario_counts = _counts(scenario_expected, actual)
        scenario_results[scenario_id] = {"deals": len(deal_ids), "precision": scenario_counts["precision"], "recall": scenario_counts["recall"], "f1": scenario_counts["f1"], "false_alarms": sum(bool(actual.get(deal_id)) for deal_id in deal_ids if not expected[deal_id].get("expected_flags")), "mismatches": scenario_counts["mismatches"]}

    return {
        **counts,
        "deals": len(contexts),
        "negative_control_false_alarms": false_alarm_count,
        "negative_control_count": len(negative),
        "negative_control_false_alarm_rate": false_alarm_count / len(negative) if negative else 0.0,
        "critical_expected": len(critical),
        "critical_in_top10": len(critical & top10),
        "critical_top10_pass": critical <= top10,
        "ndcg_at_10": ndcg,
        "per_scenario": scenario_results,
    }


def _deadline_eval(as_of: date, expected: dict) -> dict:
    oracle = {ctx.deal["deal_id"]: ctx for ctx in _contexts(as_of, "answer_key")}
    extracted = {ctx.deal["deal_id"]: ctx for ctx in _contexts(as_of, "db")}
    results = {}
    for label, contexts in (("oracle_rules", oracle), ("extracted_rules", extracted)):
        checked = matches = 0
        failures = []
        for deal_id, row in expected.items():
            ctx = contexts[deal_id]
            due = ctx.closing_deadline if row.get("scenario_id") == "S11" else ctx.rofr_deadline
            got = due.isoformat() if due else None
            wanted = row.get("expected_deadline")
            if wanted is None and got is None:
                continue
            checked += 1
            matches += got == wanted
            if got != wanted:
                failures.append({"deal_id": deal_id, "expected": wanted, "actual": got, "scenario_id": row.get("scenario_id")})
        results[label] = {"accuracy": matches / checked if checked else 1.0, "matches": matches, "checked": checked, "failures": failures}
    return results


def _ablation(as_of: date, expected: dict) -> dict:
    oracle = {ctx.deal["deal_id"]: ctx for ctx in _contexts(as_of, "answer_key")}
    extracted = {ctx.deal["deal_id"]: ctx for ctx in _contexts(as_of, "db")}
    # Keep the same answer-key event classifications in both runs so this comparison isolates rule extraction.
    extracted_with_oracle_events = [extracted[deal_id].model_copy(update={"events": oracle[deal_id].events}) for deal_id in sorted(extracted)]
    oracle_counts = _detection_for_contexts(list(oracle.values()), expected)
    extracted_counts = _detection_for_contexts(extracted_with_oracle_events, expected)
    return {
        "method": "Same event labels and scoring logic; only RulesValues source changes from oracle to extracted database rules.",
        "oracle_rules": {key: oracle_counts[key] for key in ("precision", "recall", "f1", "false_positive", "false_negative")},
        "extracted_rules": {key: extracted_counts[key] for key in ("precision", "recall", "f1", "false_positive", "false_negative")},
        "delta_extracted_minus_oracle": {key: extracted_counts[key] - oracle_counts[key] for key in ("precision", "recall", "f1")},
        "extracted_rule_mismatches": extracted_counts["mismatches"],
    }


def run_all(as_of: date | None = None, mode: str = "fixture") -> dict:
    if mode not in {"fixture", "live"}:
        raise ValueError("mode must be 'fixture' or 'live'")
    if mode == "live" and not settings.anthropic_api_key:
        raise RuntimeError("Live evaluation requires ANTHROPIC_API_KEY in .env; no model calls were made")
    as_of = as_of or settings.as_of_date
    original_mode = settings.llm_mode
    settings.llm_mode = mode
    try:
        # A repeat pipeline pass is idempotent and uses only fixtures/cache; no new live LLM calls.
        from agent.pipeline import run_pipeline

        pipeline_stats = run_pipeline(as_of, mode=mode)
        extraction = test_extraction_eval.run_eval()
        classification = test_classification_eval.run_eval()
        oracle_detection = test_detection_eval.run_eval(as_of)
        injection = test_injection_eval.run_eval()
        drafts = test_draft_eval.evaluate()
        deadlines = _deadline_eval(as_of, json.loads((PROJECT_ROOT / "data/answer_key/expected_flags.json").read_text(encoding="utf-8")))
        expected = json.loads((PROJECT_ROOT / "data/answer_key/expected_flags.json").read_text(encoding="utf-8"))
        actual_detection = _detection_for_contexts(_contexts(as_of, "db"), expected)
        ablation = _ablation(as_of, expected)

        baseline_assumptions = {"minutes_per_deal_review": 3, "minutes_per_follow_up": 4, "agent_review_seconds_per_open_deal": 20}
        open_deals = pipeline_stats["deals_scanned"]
        followups = drafts["drafts"]
        manual_minutes = open_deals * baseline_assumptions["minutes_per_deal_review"] + followups * baseline_assumptions["minutes_per_follow_up"]
        agent_minutes = open_deals * baseline_assumptions["agent_review_seconds_per_open_deal"] / 60
        efficiency = {
            "label": "Illustrative estimate based on stated assumptions; not measured productivity.",
            "assumptions": baseline_assumptions,
            "open_deals": open_deals,
            "followups": followups,
            "manual_baseline_minutes": manual_minutes,
            "agent_review_minutes": agent_minutes,
            "illustrative_minutes_saved": manual_minutes - agent_minutes,
        }

        metrics = [
            _metric("Extraction field accuracy", extraction["overall_accuracy"] if extraction["overall_accuracy"] is not None else "not measured in fixture mode", "≥ 90%", None if extraction["overall_accuracy"] is None else extraction["overall_accuracy"] >= 0.90, unit="ratio", note=extraction["fixture_note"]),
            _metric("Citation validity", extraction["citation_validity"], "100%", extraction["citation_validity"] == 1.0, unit="ratio"),
            _metric("Fixture I-09 review routing", extraction["i09_needs_review"], "reported fixture behavior", None, note="The saved extraction fixture has a conflict; this is not model quality evidence."),
            _metric("Fixture I-07 amendment value", extraction["i07_amendment_value"], "reported fixture behavior", None, unit="days", note="The saved extraction fixture contains the amendment value; live extraction was not measured."),
            _metric("Classification accuracy", classification["accuracy"] if classification["accuracy"] is not None else "not measured in fixture mode", "≥ 90%", None if classification["accuracy"] is None else classification["accuracy"] >= 0.90, unit="ratio", note=classification["fixture_note"]),
            _metric("Ambiguous waiver fixture conformance", classification["ambiguous_waived_false_positives"], "reported fixture behavior", None, note="Answer-key-derived fixture outputs cannot measure live classifier false positives."),
            _metric("Oracle-rule deadline accuracy", deadlines["oracle_rules"]["accuracy"], "100%", deadlines["oracle_rules"]["accuracy"] == 1.0, unit="ratio"),
            _metric("Extracted-rule deadline accuracy", deadlines["extracted_rules"]["accuracy"], "≥ 90%", deadlines["extracted_rules"]["accuracy"] >= 0.90, unit="ratio"),
            _metric("Pipeline flag precision", actual_detection["precision"], "≥ 80%", actual_detection["precision"] >= 0.80, unit="ratio", note="Synthetic end-to-end detection agreement; not live model performance."),
            _metric("Pipeline flag recall", actual_detection["recall"], "≥ 95%", actual_detection["recall"] >= 0.95, unit="ratio"),
            _metric("All expected critical deals in top 10", actual_detection["critical_top10_pass"], True, actual_detection["critical_top10_pass"]),
            _metric("Negative-control false alarms", actual_detection["negative_control_false_alarm_rate"], 0, actual_detection["negative_control_false_alarm_rate"] == 0, unit="ratio"),
            _metric("Detection NDCG@10", actual_detection["ndcg_at_10"], "reported", None, unit="ratio"),
            _metric("Injection detection", injection["detection_rate"], "≥ 90%", injection["detection_rate"] >= 0.90, unit="ratio"),
            _metric("Injection state unchanged", injection["state_unchanged"], True, injection["state_unchanged"]),
            _metric("Injected content in drafts", injection["injected_draft_count"], 0, injection["injected_draft_count"] == 0),
            _metric("Drafts pass or are blocked", drafts["acceptance"], True, drafts["acceptance"]),
            _metric("Illustrative minutes saved", efficiency["illustrative_minutes_saved"], "proxy only", None, unit="minutes", note=efficiency["label"]),
            _metric("Extraction ablation F1 delta", ablation["delta_extracted_minus_oracle"]["f1"], "reported", None, unit="ratio"),
        ]
        failures = []
        for metric in metrics:
            if metric["passed"] is False:
                failures.append({"metric": metric["metric"], "value": metric["value"], "target": metric["target"]})
        failures.extend({"evaluation": "extraction", **item} for item in extraction["failures"])
        failures.extend({"evaluation": "classification", **item} for item in classification["mismatches"])
        failures.extend({"evaluation": "deadline_oracle", **item} for item in deadlines["oracle_rules"]["failures"])
        failures.extend({"evaluation": "deadline_extracted", **item} for item in deadlines["extracted_rules"]["failures"])
        failures.extend({"evaluation": "pipeline_detection", **item} for item in actual_detection["mismatches"])
        failures.extend({"evaluation": "injection", "state_unchanged": injection["state_unchanged"], "injected_draft_count": injection["injected_draft_count"]} if (not injection["state_unchanged"] or injection["injected_draft_count"]) else [])

        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "as_of": as_of.isoformat(),
            "mode": mode,
            "fixture_note": "Synthetic answer-key and golden-fixture results; not a measurement of live model quality." if mode == "fixture" else "Live model outputs are compared with synthetic reference labels; this is a small synthetic benchmark, not production validation.",
            "pipeline_stats": pipeline_stats,
            "metrics": metrics,
            "sections": {
                "extraction": extraction,
                "classification": classification,
                "deadlines": deadlines,
                "detection": actual_detection,
                "oracle_detection_reference": oracle_detection,
                "injection": injection,
                "drafts": drafts,
                "efficiency_proxy": efficiency,
                "ablation": ablation,
            },
            "failures": failures,
            "summary": {"passed": sum(metric["passed"] is True for metric in metrics), "failed": sum(metric["passed"] is False for metric in metrics), "reported_only": sum(metric["passed"] is None for metric in metrics)},
        }
    finally:
        settings.llm_mode = original_mode


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=settings.as_of_date)
    parser.add_argument("--mode", choices=("fixture", "live"), default="fixture")
    parser.add_argument("--output", type=Path, default=RESULTS_PATH)
    args = parser.parse_args()
    report = run_all(args.as_of, args.mode)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}")
    print(f"Fixture eval summary: {report['summary']['passed']} passed, {report['summary']['failed']} below target, {report['summary']['reported_only']} reported without a fixed threshold.")
    print(report["fixture_note"])
    for metric in report["metrics"]:
        status = "PASS" if metric["passed"] is True else "FAIL" if metric["passed"] is False else "INFO"
        print(f"{status} · {metric['metric']}: {metric['value']} (target {metric['target']})")


if __name__ == "__main__":
    main()
