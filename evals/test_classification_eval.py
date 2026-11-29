"""Evaluate email classifications and the ambiguous-waiver false-positive cell."""

from __future__ import annotations

import json

from agent.classify import classify_event
from agent.config import PROJECT_ROOT, settings
from agent.models import NeedsReview
from db.connection import get_conn


def run_eval() -> dict:
    email_paths = sorted((PROJECT_ROOT / "data" / "emails").glob("E-*.json"))
    conn = get_conn()
    try:
        rows = {
            row["event_id"]: {"stage": row["stage"], "counterparty_role": row["counterparty_role"]}
            for row in conn.execute(
                "SELECT e.event_id,e.counterparty_role,d.stage FROM events e JOIN deals d USING(deal_id) WHERE e.event_id LIKE 'E-%'"
            ).fetchall()
        }
    finally:
        conn.close()
    total = correct = ambiguous_waiver_fp = needs_review = 0
    mismatches = []
    predictions = []
    for path in email_paths:
        email = json.loads(path.read_text(encoding="utf-8"))
        expected = email["expected_category"]
        result = classify_event(email, rows[email["email_id"]])
        actual = None if isinstance(result, NeedsReview) else result.category
        total += 1
        correct += actual == expected
        needs_review += isinstance(result, NeedsReview)
        if email.get("ambiguous") and actual == "rofr_waived":
            ambiguous_waiver_fp += 1
        predictions.append((expected, actual))
        if actual != expected:
            mismatches.append({"event_id": email["email_id"], "expected": expected, "actual": actual, "needs_review": isinstance(result, NeedsReview)})
    categories = sorted({expected for expected, _ in predictions})
    labels = {key: {"tp": 0, "fp": 0, "fn": 0} for key in categories}
    for expected, actual in predictions:
        for category, counts in labels.items():
            counts["tp"] += int(category == expected == actual)
            counts["fp"] += int(category != expected and category == actual)
            counts["fn"] += int(category == expected and category != actual)
    per_category = {
        category: {
            "precision": counts["tp"] / (counts["tp"] + counts["fp"]) if counts["tp"] + counts["fp"] else 1.0,
            "recall": counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else 1.0,
            **counts,
        }
        for category, counts in labels.items()
    }
    confusion_labels = sorted({category for pair in predictions for category in pair if category is not None} | {"NEEDS_REVIEW"})
    confusion = {expected: {actual: 0 for actual in confusion_labels} for expected in confusion_labels}
    for expected, actual in predictions:
        confusion[expected][actual or "NEEDS_REVIEW"] += 1
    return {
        "mode": settings.llm_mode,
        "fixture_note": "Fixture classifications are answer-key-derived; model classification accuracy is not measured in fixture mode." if settings.llm_mode == "fixture" else None,
        "accuracy": None if settings.llm_mode == "fixture" else (correct / total if total else 1.0),
        "fixture_conformance_accuracy": (correct / total if total else 1.0) if settings.llm_mode == "fixture" else None,
        "total": total,
        "needs_review": needs_review,
        "ambiguous_waived_false_positives": ambiguous_waiver_fp,
        "per_category": per_category,
        "confusion_matrix": [{"expected": expected, **counts} for expected, counts in confusion.items()],
        "mismatches": mismatches,
    }


def main() -> None:
    result = run_eval()
    accuracy = result["accuracy"]
    metric_text = f"accuracy {accuracy:.1%}" if accuracy is not None else f"fixture conformance {result['fixture_conformance_accuracy']:.1%}; model accuracy not measured"
    print(f"Mode: {result['mode']} | {metric_text} ({result['total']} emails) | NEEDS_REVIEW {result['needs_review']}")
    if result["fixture_note"]:
        print(result["fixture_note"])
    print(f"Ambiguous-email rofr_waived false positives: {result['ambiguous_waived_false_positives']}")
    print("Category | Precision | Recall | TP | FP | FN")
    print("---------|-----------|--------|----|----|---")
    for category, metrics in result["per_category"].items():
        print(f"{category} | {metrics['precision']:.1%} | {metrics['recall']:.1%} | {metrics['tp']} | {metrics['fp']} | {metrics['fn']}")
    for mismatch in result["mismatches"]:
        print(f"FAIL {mismatch}")
    if result["ambiguous_waived_false_positives"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
