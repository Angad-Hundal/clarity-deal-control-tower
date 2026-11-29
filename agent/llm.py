"""Anthropic structured-output wrapper with deterministic cache and fixture modes."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import UTC, datetime
from threading import Lock
from typing import TypeVar

import anthropic
from pydantic import BaseModel, ValidationError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from agent.config import PROJECT_ROOT, settings
from agent.models import NeedsReview

ModelT = TypeVar("ModelT", bound=BaseModel)
FIXTURE_ROOT = PROJECT_ROOT / "data" / "fixtures"

_stats = {"llm_calls": 0, "cache_hits": 0, "fixture_hits": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0}
_stats_lock = Lock()


class FixtureMissing(FileNotFoundError):
    """Raised when fixture mode has no saved response for the requested input."""


def get_stats(*, reset: bool = False) -> dict:
    with _stats_lock:
        current = dict(_stats)
        if reset:
            for key in _stats:
                _stats[key] = 0 if key != "latency_ms" else 0.0
        return current


def _canonical_json(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def cache_key_for(*, name: str, system: str, user: str, model_cls: type[BaseModel], prompt_version: str) -> tuple[str, dict]:
    request = {"name": name, "system": system, "user": user, "schema": model_cls.model_json_schema()}
    material = f"{settings.claude_model}|{prompt_version}|{_canonical_json(request)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest(), request


def _fixture_id(user: str) -> str | None:
    match = re.search(r"(?m)^Fixture ID:\s*([A-Za-z0-9_-]+)\s*$", user)
    return match.group(1) if match else None


def _read_cache(key: str) -> dict | None:
    from db.connection import get_conn, init_db

    init_db(reset=False)
    conn = get_conn()
    try:
        row = conn.execute("SELECT response_json FROM llm_cache WHERE cache_key=?", (key,)).fetchone()
        if row is None:
            return None
        return json.loads(row["response_json"])
    finally:
        conn.close()


def _write_cache(key: str, output: dict, stats: dict) -> None:
    from db.connection import get_conn, init_db

    init_db(reset=False)
    conn = get_conn()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (cache_key,response_json,created_at) VALUES (?,?,?)",
                (key, json.dumps({"output": output, "stats": stats}, sort_keys=True, separators=(",", ":")), datetime.now(UTC).isoformat()),
            )
    finally:
        conn.close()


def _read_fixture(name: str, fixture_id: str | None, key: str) -> dict | None:
    if not fixture_id:
        path = FIXTURE_ROOT / f"{key}.json"
        if path.is_file():
            row = json.loads(path.read_text(encoding="utf-8"))
            return row.get("response_json", row.get("output")) if row.get("cache_key") == key else None
        return None
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    fixture_path = FIXTURE_ROOT / f"{safe_name}.json"
    if not fixture_path.is_file():
        return None
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    row = data.get("entries", {}).get(fixture_id)
    if row is None or row.get("cache_key") != key:
        return None
    return row.get("response_json", row.get("output"))


def redact(text: str) -> str:
    """Mask email addresses, common phone formats, and long account-number runs."""
    text = re.sub(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[REDACTED_EMAIL]", text)
    text = re.sub(r"(?<!\d)\d{8,}(?!\d)", "[REDACTED_ACCOUNT]", text)
    phone = re.compile(r"(?<!\d)(?:\+?\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
    return phone.sub("[REDACTED_PHONE]", text)


@retry(
    retry=retry_if_exception_type((anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError)),
    wait=wait_exponential(multiplier=0.5, min=1, max=8),
    stop=stop_after_attempt(4),
    reraise=True,
)
def _api_call(*, name: str, system: str, user: str, model_cls: type[BaseModel]) -> tuple[dict, dict]:
    if not settings.anthropic_api_key:
        raise RuntimeError("LLM_MODE=live requires ANTHROPIC_API_KEY; switch to LLM_MODE=fixture for offline use")
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    tool_name = re.sub(r"[^A-Za-z0-9_-]", "_", name)[:64] or "structured_result"
    started = time.perf_counter()
    with _stats_lock:
        _stats["llm_calls"] += 1
    response = client.messages.create(
        model=settings.claude_model,
        max_tokens=8192,
        temperature=0,
        system=redact(system),
        messages=[{"role": "user", "content": redact(user)}],
        tools=[{"name": tool_name, "description": "Return the validated structured result.", "input_schema": model_cls.model_json_schema()}],
        tool_choice={"type": "tool", "name": tool_name},
    )
    elapsed = (time.perf_counter() - started) * 1000
    tool_block = next((block for block in response.content if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == tool_name), None)
    usage = getattr(response, "usage", None)
    token_stats = {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        "latency_ms": round(elapsed, 3),
    }
    with _stats_lock:
        for key in ("input_tokens", "output_tokens", "latency_ms"):
            _stats[key] += token_stats[key]
    return (tool_block.input if tool_block is not None and isinstance(tool_block.input, dict) else {}), token_stats


def _validate(model_cls: type[ModelT], raw: dict) -> ModelT:
    return model_cls.model_validate(raw)


def call_structured(
    *,
    name: str,
    system: str,
    user: str,
    model_cls: type[ModelT],
    prompt_version: str,
) -> ModelT | NeedsReview:
    """Return a schema-validated tool result, using cache/fixtures before live calls."""
    key, _request = cache_key_for(name=name, system=system, user=user, model_cls=model_cls, prompt_version=prompt_version)
    cached = _read_cache(key)
    if cached is not None:
        output = cached.get("output", cached)
        try:
            result = _validate(model_cls, output)
        except ValidationError as exc:
            return NeedsReview(reason=f"Cached response failed schema validation: {exc}", raw_output=output if isinstance(output, dict) else None)
        with _stats_lock:
            _stats["cache_hits"] += 1
        return result

    if settings.llm_mode == "fixture":
        raw = _read_fixture(name, _fixture_id(user), key)
        if raw is None:
            raise FixtureMissing(f"No saved fixture for {name} / {_fixture_id(user) or key}; no API call was made")
        try:
            result = _validate(model_cls, raw)
        except ValidationError as exc:
            return NeedsReview(reason=f"Saved fixture failed schema validation: {exc}", raw_output=raw if isinstance(raw, dict) else None)
        with _stats_lock:
            _stats["fixture_hits"] += 1
        _write_cache(key, result.model_dump(mode="json"), {})
        return result

    if settings.llm_mode != "live":
        raise ValueError(f"Unsupported LLM_MODE: {settings.llm_mode!r}")

    raw, token_stats = _api_call(name=name, system=system, user=user, model_cls=model_cls)
    try:
        result = _validate(model_cls, raw)
    except ValidationError as first_error:
        retry_user = f"{user}\n\n<validation_error>\n{first_error}\nReturn corrected output using the same schema.\n</validation_error>"
        raw_retry, retry_stats = _api_call(name=name, system=system, user=retry_user, model_cls=model_cls)
        for key_name in ("input_tokens", "output_tokens", "latency_ms"):
            token_stats[key_name] += retry_stats[key_name]
        try:
            result = _validate(model_cls, raw_retry)
            raw = raw_retry
        except ValidationError as second_error:
            review = NeedsReview(reason=f"Schema validation failed twice: {second_error}", raw_output=raw_retry if isinstance(raw_retry, dict) else None)
            _write_cache(key, review.model_dump(mode="json"), token_stats)
            return review
    _write_cache(key, result.model_dump(mode="json"), token_stats)
    return result
