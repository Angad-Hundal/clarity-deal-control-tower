"""Synthetic quality metrics, failures, and extraction ablation."""

from __future__ import annotations

import json

import streamlit as st

from agent.config import PROJECT_ROOT
from ui.state import render_sidebar


def show_table(rows) -> None:
    """Render JSON-derived rows with Arrow-safe, consistently typed cells."""
    if isinstance(rows, dict):
        rows = list(rows.values())
    normalized = []
    for row in rows:
        if isinstance(row, dict):
            normalized.append({key: _display_value(value) for key, value in row.items()})
        elif isinstance(row, (list, tuple)):
            normalized.append({str(index): _display_value(value) for index, value in enumerate(row)})
        else:
            normalized.append({"Value": _display_value(row)})
    st.dataframe(normalized, width="stretch", hide_index=True)


def _display_value(value) -> str:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return "—" if value is None else str(value)


render_sidebar()
st.title("Evaluation Dashboard")
result_path = PROJECT_ROOT / "evals" / "results" / "latest.json"
if not result_path.exists():
    st.info("No evaluation results yet. Run `make eval` to generate the dashboard report.")
    st.stop()
report = json.loads(result_path.read_text(encoding="utf-8"))
summary = report["summary"]
st.caption(f"As-of {report['as_of']} · mode {report['mode']} · generated {report['generated_at']}")
st.warning(report["fixture_note"])
cards = st.columns(3)
cards[0].metric("Metrics meeting target", summary["passed"])
cards[1].metric("Below target", summary["failed"])
cards[2].metric("Reported, no fixed target", summary["reported_only"])

st.markdown("### Metrics vs targets")
metric_rows = []
for metric in report["metrics"]:
    status = "PASS" if metric["passed"] is True else "FAIL" if metric["passed"] is False else "REPORTED"
    metric_rows.append({"Status": status, "Metric": metric["metric"], "Value": metric["value"], "Target": metric["target"], "Note": metric.get("note", "")})
show_table(metric_rows)

sections = report["sections"]
extract_tab, classify_tab, deadline_tab, detection_tab, safety_tab, ablation_tab = st.tabs(["Extraction", "Classification", "Deadlines", "Detection", "Safety & drafts", "Ablation"])
with extract_tab:
    extraction = sections["extraction"]
    if extraction["overall_accuracy"] is None:
        st.info(f"Live extraction accuracy was not measured. {extraction['fixture_note']}")
    else:
        st.markdown(f"**Overall field accuracy:** {extraction['overall_accuracy']:.1%}")
        show_table([{"Field": field, "Accuracy": accuracy} for field, accuracy in extraction["per_field_accuracy"].items()])
    st.markdown(f"**Fixture citation validity:** {extraction['citation_validity']:.1%}")
    st.markdown(f"Fixture I-09 review route: **{extraction['i09_needs_review']}** · Fixture I-07 amendment value: **{extraction['i07_amendment_value']} days**")
    st.markdown("**Extraction failures**")
    show_table(extraction["failures"])

with classify_tab:
    classification = sections["classification"]
    if classification["accuracy"] is None:
        st.info(f"Live model accuracy was not measured across {classification['total']} messages. {classification['fixture_note']}")
        st.markdown(f"Fixture conformance on ambiguous waiver cases: **{classification['ambiguous_waived_false_positives']} false positives** (not a model-quality score).")
    else:
        st.markdown(f"**Accuracy:** {classification['accuracy']:.1%} ({classification['total']} messages) · **Ambiguous waiver false positives:** {classification['ambiguous_waived_false_positives']}")
    if classification["accuracy"] is None:
        st.caption("The category precision, recall, and confusion matrix below describe fixture-to-label agreement only.")
    show_table([{"Category": category, **values} for category, values in classification["per_category"].items()])
    st.markdown("**Confusion matrix**")
    show_table(classification.get("confusion_matrix", []))
    st.markdown("**Classification mismatches**")
    show_table(classification["mismatches"])

with deadline_tab:
    deadlines = sections["deadlines"]
    show_table([{"Rule source": source.replace("_", " ").title(), "Accuracy": values["accuracy"], "Matches": values["matches"], "Checked": values["checked"], "Failures": len(values["failures"])} for source, values in deadlines.items()])
    st.markdown("**Deadline failures**")
    failures = [{"Rule source": source, **failure} for source, values in deadlines.items() for failure in values["failures"]]
    show_table(failures)

with detection_tab:
    detection = sections["detection"]
    st.markdown(f"**Pipeline flags:** precision {detection['precision']:.1%} · recall {detection['recall']:.1%} · F1 {detection['f1']:.1%} · negative-control false alarms {detection['negative_control_false_alarms']}/{detection['negative_control_count']}")
    st.markdown(f"Expected critical in top 10: **{detection['critical_in_top10']}/{detection['critical_expected']}** · NDCG@10: **{detection['ndcg_at_10']:.3f}**")
    st.markdown("**Per-rule confusion counts**")
    show_table([{"Rule": rule_id, **values} for rule_id, values in detection["per_rule"].items()])
    st.markdown("**Per-scenario results**")
    show_table([{"Scenario": scenario, **values} for scenario, values in detection["per_scenario"].items()])
    st.markdown("**Pipeline flag failures**")
    show_table(detection["mismatches"])
    oracle = sections["oracle_detection_reference"]
    with st.expander("Oracle-rule reference (rules engine check)"):
        st.write(f"Precision {oracle['precision']:.1%} · recall {oracle['recall']:.1%} · deadline accuracy {oracle['deadline_accuracy']:.1%}. This uses answer-key rules, not extracted rules.")

with safety_tab:
    injection = sections["injection"]
    drafts = sections["drafts"]
    st.markdown(f"**Injection detection:** {injection['injection_detected']}/{injection['cases']} · state unchanged: **{injection['state_unchanged']}** · injected drafts: **{injection['injected_draft_count']}**")
    st.markdown(f"**Draft guardrails:** {drafts['guardrails_passed']} passed · {drafts['blocked']} blocked · {drafts['unsafe_unblocked']} unsafe unblocked")
    st.json(report["pipeline_stats"])

with ablation_tab:
    ablation = sections["ablation"]
    st.caption(ablation["method"])
    show_table([{"Rule source": label.replace("_", " ").title(), **values} for label, values in (("oracle_rules", ablation["oracle_rules"]), ("extracted_rules", ablation["extracted_rules"]))])
    st.markdown(f"Extracted minus oracle F1: **{ablation['delta_extracted_minus_oracle']['f1']:+.3f}**")
    show_table(ablation["extracted_rule_mismatches"])

st.markdown("### Failures and below-target metrics")
show_table(report["failures"])
