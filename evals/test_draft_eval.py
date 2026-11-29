"""Evaluate persisted drafts against the Round 5 safety gate."""

from __future__ import annotations

import json

from db.connection import get_conn, init_db


def evaluate() -> dict:
    init_db(reset=False)
    conn = get_conn()
    try:
        rows = conn.execute("SELECT draft_id,status,guardrail_report FROM drafts ORDER BY draft_id").fetchall()
    finally:
        conn.close()
    passing = blocked = failures = 0
    for row in rows:
        report = json.loads(row["guardrail_report"])
        ok = bool(report.get("passed"))
        if row["status"] == "BLOCKED":
            blocked += 1
        elif ok:
            passing += 1
        else:
            failures += 1
    return {"drafts": len(rows), "guardrails_passed": passing, "blocked": blocked, "unsafe_unblocked": failures, "acceptance": failures == 0}


def main() -> None:
    print(json.dumps(evaluate(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
