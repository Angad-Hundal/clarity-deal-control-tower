"""Append-only, hash-chained audit records."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime


def append_audit(conn, actor, action, entity_type, entity_id, payload: dict) -> None:
    previous = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = previous[0] if previous else "GENESIS"
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    timestamp = datetime.now(UTC).isoformat()
    digest = hashlib.sha256(
        f"{prev_hash}|{timestamp}|{actor}|{action}|{entity_type}|{entity_id}|{body}".encode()
    ).hexdigest()
    conn.execute(
        "INSERT INTO audit_log(ts,actor,action,entity_type,entity_id,payload_json,prev_hash,hash) VALUES (?,?,?,?,?,?,?,?)",
        (timestamp, actor, action, entity_type, entity_id, body, prev_hash, digest),
    )


def verify_chain(conn) -> tuple[bool, int | None]:
    previous = "GENESIS"
    for row in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
        try:
            payload = json.loads(row["payload_json"])
            body = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            expected = hashlib.sha256(
                f"{previous}|{row['ts']}|{row['actor']}|{row['action']}|{row['entity_type']}|{row['entity_id']}|{body}".encode()
            ).hexdigest()
        except (TypeError, ValueError, KeyError):
            return False, row["seq"]
        if row["prev_hash"] != previous or row["hash"] != expected:
            return False, row["seq"]
        previous = row["hash"]
    return True, None
