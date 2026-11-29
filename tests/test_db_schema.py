"""Schema and connection guarantees for Round 1."""

from __future__ import annotations

import os
import sqlite3

import pytest

from agent.config import (
    PROJECT_ROOT,
    Settings,
    _load_dotenv,
    _parse_dotenv_value,
    settings,
)
from db.connection import get_conn, init_db

EXPECTED_TABLES = {
    "issuers",
    "issuer_documents",
    "issuer_rules",
    "deals",
    "checklist_items",
    "events",
    "flags",
    "deal_scores",
    "drafts",
    "audit_log",
    "llm_cache",
    "runs",
}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "control_tower.db"))
    init_db(reset=True)
    connection = get_conn()
    try:
        yield connection
    finally:
        connection.close()


def test_all_tables_exist(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    assert {row["name"] for row in rows} == EXPECTED_TABLES


def test_foreign_keys_enabled(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_deal_requires_existing_issuer(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO deals (
                deal_id, issuer_id, buyer_name, buyer_type, seller_name, seller_type,
                share_class, shares, price_per_share, agreed_at, stage, stage_entered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "D-1",
                "missing-issuer",
                "Avery Chen",
                "individual",
                "Jordan Hale",
                "individual",
                "Common",
                100,
                10.0,
                "2026-11-01",
                "AGREED",
                "2026-11-01",
            ),
        )


def test_deal_value_is_shares_times_price(conn):
    conn.execute(
        "INSERT INTO issuers (issuer_id, name) VALUES (?, ?)",
        ("I-01", "Northwind Robotics"),
    )
    conn.execute(
        """
        INSERT INTO deals (
            deal_id, issuer_id, buyer_name, buyer_type, seller_name, seller_type,
            share_class, shares, price_per_share, agreed_at, stage, stage_entered_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "D-1",
            "I-01",
            "Avery Chen",
            "individual",
            "Jordan Hale",
            "individual",
            "Common",
            250,
            40.0,
            "2026-11-01",
            "AGREED",
            "2026-11-01",
        ),
    )
    row = conn.execute(
        "SELECT deal_value FROM deals WHERE deal_id = ?", ("D-1",)
    ).fetchone()
    assert row["deal_value"] == 10_000.0


def test_audit_log_rejects_update_and_delete(conn):
    conn.execute(
        """
        INSERT INTO audit_log (
            ts, actor, action, entity_type, entity_id, payload_json, prev_hash, hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "2026-12-01T00:00:00Z",
            "system",
            "RUN_STARTED",
            "run",
            "run-1",
            "{}",
            "GENESIS",
            "abc",
        ),
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_log SET actor = 'tampered' WHERE seq = 1")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_log WHERE seq = 1")


def test_dotenv_value_strips_quotes_and_inline_comments():
    assert _parse_dotenv_value('  "sk-test"  ') == "sk-test"
    assert _parse_dotenv_value("fixture # offline") == "fixture"
    assert _parse_dotenv_value("") == ""


def test_dotenv_file_supplies_api_key_when_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text('ANTHROPIC_API_KEY="sk-from-dotenv"\n', encoding="utf-8")
    _load_dotenv(env_file)
    try:
        assert os.environ["ANTHROPIC_API_KEY"] == "sk-from-dotenv"
    finally:
        os.environ.pop("ANTHROPIC_API_KEY", None)


def test_dotenv_does_not_override_existing_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "already-set")
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=from-file\n", encoding="utf-8")
    _load_dotenv(env_file)
    assert os.environ["ANTHROPIC_API_KEY"] == "already-set"


def test_live_mode_without_api_key_automatically_uses_fixture(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("LLM_MODE", "live")
    assert Settings.from_env().llm_mode == "fixture"


def test_env_file_is_ignored_and_example_is_not():
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "\n.env\n" in gitignore
    assert "!.env.example" in gitignore
    example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY=" in example
    assert "sk-" not in example
