from __future__ import annotations

import sqlite3

import pytest

from agent.audit import append_audit, verify_chain
from db.connection import get_conn, init_db


def test_valid_chain_and_append_only_triggers(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.config.settings.db_path", str(tmp_path / "audit.db"))
    init_db(reset=True)
    conn = get_conn()
    try:
        with conn:
            append_audit(conn, "agent", "RUN_STARTED", "run", "r1", {"as_of": "2026-12-01"})
            append_audit(conn, "agent", "RUN_FINISHED", "run", "r1", {"ok": True})
        assert verify_chain(conn) == (True, None)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_log SET payload_json='{}' WHERE seq=1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_log WHERE seq=1")
    finally:
        conn.close()


def test_tampering_breaks_chain_at_first_changed_row(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.config.settings.db_path", str(tmp_path / "tamper.db"))
    init_db(reset=True)
    conn = get_conn()
    try:
        with conn:
            append_audit(conn, "agent", "FLAG_RAISED", "flag", "D-1:R01", {"weight": 40})
            append_audit(conn, "agent", "RUN_FINISHED", "run", "r1", {})
        conn.execute("DROP TRIGGER audit_no_update")
        conn.execute("UPDATE audit_log SET payload_json='{""weight"":41}' WHERE seq=1")
        assert verify_chain(conn) == (False, 1)
    finally:
        conn.close()
