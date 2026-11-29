"""Synthetic quality metrics, failures, and extraction ablation."""

from __future__ import annotations

import json

import streamlit as st

from agent.config import PROJECT_ROOT
from ui.state import render_sidebar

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
st.dataframe(metric_rows, use_container_width=True, hide_index=True)

sections = report["sections"]
extract_tab, classify_tab, deadline_tab, detection_tab, safety_tab, ablation_tab = st.tabs(["Extraction", "Classification", "Deadlines", "Detection", "Safety & drafts", "Ablation"])
with extract_tab:
    extraction = sections["extraction"]
    st.markdown(f"**Overall field accuracy:** {extraction['overall_accuracy']:.1%} · **Citation validity:** {extraction['citation_validity']:.1%}")
    st.dataframe([{"Field": field, "Accuracy": accuracy} for field, accuracy in extraction["per_field_accuracy"].items()], use_container_width=True, hide_index=True)
    st.markdown(f"I-09 review status: **{extraction['i09_needs_review']}** · I-07 amendment period: **{extraction['i07_amendment_value']} days**")
    st.markdown("**Extraction failures**")
    st.dataframe(extraction["failures"], use_container_width=True, hide_index=True)

with classify_tab:
    classification = sections["classification"]
    st.markdown(f"**Accuracy:** {classification['accuracy']:.1%} ({classification['total']} messages) · **Ambiguous waiver false positives:** {classification['ambiguous_waived_false_positives']}")
    st.dataframe([{"Category": category, **values} for category, values in classification["per_category"].items()], use_container_width=True, hide_index=True)
    st.markdown("**Confusion matrix**")
    st.dataframe(classification.get("confusion_matrix", []), use_container_width=True, hide_index=True)
    st.markdown("**Classification mismatches**")
    st.dataframe(classification["mismatches"], use_container_width=True, hide_index=True)

with deadline_tab:
    deadlines = sections["deadlines"]
    st.dataframe([{"Rule source": source.replace("_", " ").title(), "Accuracy": values["accuracy"], "Matches": values["matches"], "Checked": values["checked"], "Failures": len(values["failures"])} for source, values in deadlines.items()], use_container_width=True, hide_index=True)
    st.markdown("**Deadline failures**")
    failures = [{"Rule source": source, **failure} for source, values in deadlines.items() for failure in values["failures"]]
    st.dataframe(failures, use_container_width=True, hide_index=True)

with detection_tab:
    detection = sections["detection"]
    st.markdown(f"**Pipeline flags:** precision {detection['precision']:.1%} · recall {detection['recall']:.1%} · F1 {detection['f1']:.1%} · negative-control false alarms {detection['negative_control_false_alarms']}/{detection['negative_control_count']}")
    st.markdown(f"Expected critical in top 10: **{detection['critical_in_top10']}/{detection['critical_expected']}** · NDCG@10: **{detection['ndcg_at_10']:.3f}**")
    st.markdown("**Per-rule confusion counts**")
    st.dataframe([{"Rule": rule_id, **values} for rule_id, values in detection["per_rule"].items()], use_container_width=True, hide_index=True)
    st.markdown("**Per-scenario results**")
    st.dataframe([{"Scenario": scenario, **values} for scenario, values in detection["per_scenario"].items()], use_container_width=True, hide_index=True)
    st.markdown("**Pipeline flag failures**")
    st.dataframe(detection["mismatches"], use_container_width=True, hide_index=True)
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
    st.dataframe([{"Rule source": label.replace("_", " ").title(), **values} for label, values in (("oracle_rules", ablation["oracle_rules"]), ("extracted_rules", ablation["extracted_rules"]))], use_container_width=True, hide_index=True)
    st.markdown(f"Extracted minus oracle F1: **{ablation['delta_extracted_minus_oracle']['f1']:+.3f}**")
    st.dataframe(ablation["extracted_rule_mismatches"], use_container_width=True, hide_index=True)

st.markdown("### Failures and below-target metrics")
st.dataframe(report["failures"], use_container_width=True, hide_index=True)
