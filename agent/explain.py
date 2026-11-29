"""LLM explanation with a deterministic numeric/date invention check."""

from __future__ import annotations

import json
import re

from pydantic import BaseModel

from agent.llm import FixtureMissing, NeedsReview, call_structured


class Explanation(BaseModel):
    explanation: str
    recommended_next_step: str


EXPLANATION_PROMPT_VERSION = "deal-explanation-v1"
EXPLANATION_SYSTEM = "Explain only the supplied deal facts in 2–3 plain sentences and give one concise recommended next step. Do not add numbers or dates absent from the facts. Return the result using the provided schema."
_NUMBER_OR_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|(?<!\w)\$?\d[\d,]*(?:\.\d+)?%?(?!\w)")


def _tokens(value: str) -> set[str]:
    return {item.replace(",", "") for item in _NUMBER_OR_DATE.findall(value)}


def template_explanation(facts: dict) -> dict:
    deal_id = str(facts.get("deal_id", "This deal"))
    flags = facts.get("flags", [])
    if flags:
        flag = flags[0]
        reason = f"{flag.get('rule_id')} is open at {flag.get('severity')} severity."
    else:
        reason = "No active risk flags were identified."
    reason += " The assessment uses the deal facts currently recorded in the system."
    deadline = facts.get("deadline")
    if deadline:
        reason += f" The current deadline is {deadline}."
    gaps = facts.get("missing_items", [])
    if gaps:
        labels = ", ".join(str(item).replace("_", " ") for item in gaps)
        reason = f"Outstanding transfer items: {labels}. The assessment uses the deal facts currently recorded in the system."
    next_step = f"Review {', '.join(gaps)} for {deal_id}." if gaps else f"Review the open items for {deal_id}."
    return {"explanation": f"{deal_id}: {reason}", "recommended_next_step": next_step, "source": "template"}


def explain(facts: dict, *, fixture_id: str = "") -> dict:
    user = f"Fixture ID: {fixture_id or facts.get('deal_id', 'deal')}\nFacts JSON:\n{json.dumps(facts, sort_keys=True, default=str)}"
    try:
        result = call_structured(name="deal_explanation", system=EXPLANATION_SYSTEM, user=user, model_cls=Explanation, prompt_version=EXPLANATION_PROMPT_VERSION)
    except (FixtureMissing, RuntimeError):
        return template_explanation(facts)
    if isinstance(result, NeedsReview):
        return template_explanation(facts)
    output = f"{result.explanation}\n{result.recommended_next_step}"
    input_tokens = _tokens(json.dumps(facts, sort_keys=True, default=str))
    if not _tokens(output).issubset(input_tokens):
        return template_explanation(facts)
    return {"explanation": result.explanation, "recommended_next_step": result.recommended_next_step, "source": "llm"}
