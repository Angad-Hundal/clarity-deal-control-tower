"""Compare the Round 3 rules engine with its synthetic answer key."""

from __future__ import annotations

import json
from datetime import date

from agent.config import PROJECT_ROOT, settings
from agent.risk import evaluate_deal, rank_deals
from db.connection import get_conn
from db.queries import load_deal_context


def run_eval(as_of: date | None = None) -> dict:
    as_of=as_of or settings.as_of_date
    answer_path=PROJECT_ROOT/"data"/"answer_key"/"expected_flags.json"
    expected=json.loads(answer_path.read_text(encoding="utf-8"))
    conn=get_conn()
    try:
        deal_ids=[row[0] for row in conn.execute("SELECT deal_id FROM deals ORDER BY deal_id").fetchall()]
        contexts=[load_deal_context(conn,deal_id,as_of,rules_source="answer_key") for deal_id in deal_ids]
    finally:
        conn.close()
    actual={ctx.deal["deal_id"]:{flag.rule_id for flag in evaluate_deal(ctx)} for ctx in contexts}
    contexts_by_id={ctx.deal["deal_id"]:ctx for ctx in contexts}
    per_rule={rule_id:{"tp":0,"fp":0,"fn":0} for rule_id in (f"R{i:02d}" for i in range(1,14))}
    true_positive=false_positive=false_negative=0
    for deal_id in set(expected)|set(actual):
        target=set(expected.get(deal_id,{}).get("expected_flags",[]))
        got=actual.get(deal_id,set())
        true_positive+=len(target&got)
        false_positive+=len(got-target)
        false_negative+=len(target-got)
        for rule_id,counts in per_rule.items():
            counts["tp"] += int(rule_id in target and rule_id in got)
            counts["fp"] += int(rule_id not in target and rule_id in got)
            counts["fn"] += int(rule_id in target and rule_id not in got)
    ranked=rank_deals(contexts)
    top10={row["deal_id"] for row in ranked[:10]}
    ranked_by_id={row["deal_id"]:row for row in ranked}
    critical={deal_id for deal_id,value in expected.items() if value.get("expected_tier")=="CRITICAL"}
    negative={deal_id for deal_id,value in expected.items() if value.get("scenario_id")=="S13"}
    negative_false=sum(bool(actual.get(deal_id,set())) for deal_id in negative)
    tier_mismatches={}
    deadline_mismatches={}
    comparable_tiers=0
    tier_matches=0
    deadline_checks=0
    deadline_matches=0
    for deal_id,value in expected.items():
        expected_tier=value.get("expected_tier")
        if expected_tier in {"CRITICAL","HIGH","MEDIUM","LOW"}:
            comparable_tiers+=1
            got_tier=ranked_by_id[deal_id]["tier"]
            tier_matches+=got_tier==expected_tier
            if got_tier!=expected_tier:
                tier_mismatches[deal_id]={"expected":expected_tier,"actual":got_tier}
        expected_due=value.get("expected_deadline")
        ctx=contexts_by_id[deal_id]
        got_due=ctx.closing_deadline if value.get("scenario_id")=="S11" else ctx.rofr_deadline
        if expected_due is not None or got_due is not None:
            deadline_checks+=1
            got_iso=got_due.isoformat() if got_due else None
            deadline_matches+=got_iso==expected_due
            if got_iso!=expected_due:
                deadline_mismatches[deal_id]={"expected":expected_due,"actual":got_iso}
    result={
        "deals":len(contexts),"true_positive":true_positive,"false_positive":false_positive,"false_negative":false_negative,
        "precision":true_positive/(true_positive+false_positive) if true_positive+false_positive else 1.0,
        "recall":true_positive/(true_positive+false_negative) if true_positive+false_negative else 1.0,
        "negative_control_false_alarm_rate":negative_false/len(negative) if negative else 0.0,
        "negative_control_false_alarms":negative_false,"negative_control_count":len(negative),
        "critical_expected":len(critical),"critical_in_top10":len(critical&top10),"critical_top10_pass":critical<=top10,
        "tier_accuracy":tier_matches/comparable_tiers if comparable_tiers else 1.0,"tier_checks":comparable_tiers,"tier_mismatches":tier_mismatches,
        "deadline_accuracy":deadline_matches/deadline_checks if deadline_checks else 1.0,"deadline_checks":deadline_checks,"deadline_mismatches":deadline_mismatches,
        "per_rule":per_rule,
        "mismatches":{deal_id:{"expected":sorted(expected.get(deal_id,{}).get("expected_flags",[])),"actual":sorted(actual.get(deal_id,set()))} for deal_id in expected if set(expected[deal_id].get("expected_flags",[]))!=actual.get(deal_id,set())},
    }
    return result


def main() -> None:
    result=run_eval()
    print(f"Deals: {result['deals']} | precision {result['precision']:.1%} | recall {result['recall']:.1%}")
    print(f"Negative controls: {result['negative_control_false_alarms']}/{result['negative_control_count']} false alarms ({result['negative_control_false_alarm_rate']:.1%})")
    print(f"Expected critical in top 10: {result['critical_in_top10']}/{result['critical_expected']} ({'PASS' if result['critical_top10_pass'] else 'FAIL'})")
    deadline_matched=result["deadline_checks"]-len(result["deadline_mismatches"])
    print(f"Deadline accuracy: {deadline_matched}/{result['deadline_checks']} ({result['deadline_accuracy']:.1%})")
    tier_matched=result["tier_checks"]-len(result["tier_mismatches"])
    print(f"Scored-tier match: {tier_matched}/{result['tier_checks']} ({result['tier_accuracy']:.1%}); NEEDS_REVIEW labels excluded.")
    print("Rule | TP | FP | FN | Precision | Recall")
    print("-----|----|----|----|-----------|-------")
    for rule_id,counts in result["per_rule"].items():
        p=counts["tp"]/(counts["tp"]+counts["fp"]) if counts["tp"]+counts["fp"] else 1.0
        r=counts["tp"]/(counts["tp"]+counts["fn"]) if counts["tp"]+counts["fn"] else 1.0
        print(f"{rule_id} | {counts['tp']} | {counts['fp']} | {counts['fn']} | {p:.1%} | {r:.1%}")
    print("Deal mismatches:")
    for deal_id,details in result["mismatches"].items():
        print(f"{deal_id}: expected={details['expected']} actual={details['actual']}")
    for deal_id,details in result["deadline_mismatches"].items():
        print(f"Deadline {deal_id}: expected={details['expected']} actual={details['actual']}")
    for deal_id,details in result["tier_mismatches"].items():
        print(f"Tier {deal_id}: expected={details['expected']} actual={details['actual']}")
    if (
        not result["critical_top10_pass"]
        or result["recall"] < 0.95
        or result["precision"] < 0.80
        or result["deadline_accuracy"] < 1.0
        or result["negative_control_false_alarm_rate"] > 0.0
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
