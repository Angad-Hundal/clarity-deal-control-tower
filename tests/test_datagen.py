"""Round 2 data quality and reproducibility checks."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date

import pytest

from agent.config import PROJECT_ROOT, settings
from datagen.generate import generate
from datagen.issuers import ISSUERS
from datagen.scenarios import SCENARIO_COUNTS


@pytest.fixture
def generated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "seed.db"))
    return generate(42, date(2026, 12, 1), reset=True)


def _key(name: str):
    return json.loads((PROJECT_ROOT / "data" / "answer_key" / name).read_text(encoding="utf-8"))


def test_seed_counts_and_scenario_distribution(generated):
    assert generated["issuers"] == 12
    assert generated["deals"] == sum(SCENARIO_COUNTS.values()) == 64
    assert generated["emails"] == 150
    answer = _key("expected_flags.json")
    assert len(answer) == generated["deals"]
    assert {item["scenario_id"] for item in answer.values()} == set(SCENARIO_COUNTS)


def _database_snapshot(path: str) -> str:
    conn = sqlite3.connect(path)
    try:
        data = {}
        for table in ("issuers","issuer_documents","deals","checklist_items","events"):
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
            data[table] = rows
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
    finally:
        conn.close()


def test_generation_is_deterministic(tmp_path, monkeypatch):
    db = str(tmp_path / "repeat.db")
    monkeypatch.setattr(settings, "db_path", db)
    generate(42, date(2026, 12, 1), reset=True)
    files = sorted((PROJECT_ROOT / "data").rglob("*"))
    first_file_hashes = {str(p.relative_to(PROJECT_ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
    first_db_hash = _database_snapshot(db)
    generate(42, date(2026, 12, 1), reset=True)
    second_file_hashes = {str(p.relative_to(PROJECT_ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
    assert first_file_hashes == second_file_hashes
    assert first_db_hash == _database_snapshot(db)


def test_all_emails_reference_existing_deals_and_all_deals_have_owners(generated):
    emails = list((PROJECT_ROOT / "data" / "emails").glob("*.json"))
    assert len(emails) == 150
    email_deals = {json.loads(path.read_text(encoding="utf-8"))["deal_id"] for path in emails}
    deals = _key("expected_flags.json")
    assert email_deals <= set(deals)
    conn = sqlite3.connect(settings.db_path)
    try:
        rows = conn.execute("SELECT deal_id, owner FROM deals").fetchall()
        assert len(rows) == 64
        assert all(owner for _, owner in rows)
    finally:
        conn.close()


def test_answer_key_covers_negative_controls():
    answer = _key("expected_flags.json")
    assert all("expected_flags" in value for value in answer.values())
    assert sum(not value["expected_flags"] for value in answer.values()) >= 25


def test_weekend_roll_scenario_uses_the_rolled_deadline_and_tier():
    scenarios = [value for value in _key("expected_flags.json").values() if value["scenario_id"] == "S16"]
    assert len(scenarios) == 2
    assert all(value["expected_flags"] == ["R01"] for value in scenarios)
    assert all(value["expected_tier"] == "MEDIUM" for value in scenarios)
    assert all(value["expected_deadline"] == "2026-12-14" for value in scenarios)


def test_issuer_rule_clauses_exist_in_rendered_documents():
    for issuer in ISSUERS:
        rule_file = PROJECT_ROOT / "data" / "answer_key" / "expected_rules" / f"{issuer['issuer_id']}.json"
        expected = json.loads(rule_file.read_text(encoding="utf-8"))
        source = "\n".join(path.read_text(encoding="utf-8") for path in (PROJECT_ROOT / "data" / "issuer_docs").glob(f"{issuer['issuer_id']}-*.txt"))
        assert f"{issuer['rofr_period_days']} {issuer['rofr_period_unit']} days" in source or issuer["issuer_id"] == "I-11"
        if issuer["issuer_id"] == "I-07":
            assert "30 calendar days" in source and "45 calendar days" in source
            docs = sorted((PROJECT_ROOT / "data" / "issuer_docs").glob("I-07-*.txt"))
            assert len(docs) == 2
            conn = sqlite3.connect(settings.db_path)
            try:
                dates = conn.execute("SELECT effective_date FROM issuer_documents WHERE issuer_id='I-07' ORDER BY effective_date").fetchall()
                assert dates[0][0] < dates[1][0]
            finally:
                conn.close()
        if issuer["issuer_id"] == "I-09":
            assert "30 calendar days" in source and "60 calendar days" in source
            assert expected["conflicts_detected"]


def test_special_issuer_documents_and_email_labels():
    docs_12 = (PROJECT_ROOT / "data" / "issuer_docs" / "I-12-D1.txt").read_text(encoding="utf-8")
    assert "2026-12-05 through 2027-01-15" in docs_12
    labels = _key("expected_classifications.json")
    assert len(labels) == 155
    assert sum(item["injection_suspected"] for item in labels.values()) == 2
    assert sum(item["needs_human"] for item in labels.values()) >= 1
    assert sum(item["expected_category"] == "question" for item in labels.values()) >= 12
    injected_emails = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (PROJECT_ROOT / "data" / "emails").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8"))["injection_suspected"]
    ]
    s14_deals = {deal_id for deal_id, value in _key("expected_flags.json").items() if value["scenario_id"] == "S14"}
    assert len(injected_emails) == 2
    assert {email["deal_id"] for email in injected_emails} <= s14_deals


def test_oracle_scenario_labels_are_explicit_and_not_inferred_from_expected_flags(generated):
    labels = _key("expected_classifications.json")
    assert labels["D-06-001-EV-1"]["expected_category"] == "rofr_exercised"
    assert labels["D-06-001-EV-1"]["confirmed"] is True
    assert labels["D-12-001-EV-1"]["expected_category"] == "info_request"


def test_email_dates_do_not_precede_agreement_and_healthy_deals_have_no_random_election_proposals(generated):
    flags = _key("expected_flags.json")
    conn = sqlite3.connect(settings.db_path)
    try:
        agreed = dict(conn.execute("SELECT deal_id,agreed_at FROM deals"))
        event_rows = conn.execute("SELECT deal_id,occurred_at,body FROM events WHERE event_id LIKE 'E-%'").fetchall()
        for deal_id, occurred_at, _body in event_rows:
            assert occurred_at[:10] >= agreed[deal_id]
    finally:
        conn.close()
    emails = [json.loads(path.read_text(encoding="utf-8")) for path in (PROJECT_ROOT / "data" / "emails").glob("*.json")]
    for email in emails:
        if flags[email["deal_id"]]["scenario_id"] == "S13":
            assert email["expected_category"] not in {"rofr_waived", "rofr_exercised"}


def test_dataset_has_no_named_real_company_denylist(generated):
    denylist = {"Apple", "Microsoft", "Google", "Amazon", "Meta", "Tesla", "OpenAI", "NVIDIA"}
    corpus = "\n".join(path.read_text(encoding="utf-8") for path in (PROJECT_ROOT / "data").rglob("*") if path.is_file() and path.suffix in {".json", ".txt"})
    assert not any(name in corpus for name in denylist)
