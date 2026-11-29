"""Deadline arithmetic, boundary, and independent-oracle checks."""

from __future__ import annotations

from datetime import date

import holidays

from agent.answer_key_rules import load_rules
from agent.deadlines import add_days, closing_deadline, deemed_received, rofr_deadline
from datagen.reference_dates import closing_deadline as reference_closing_deadline
from datagen.reference_dates import rofr_deadline as reference_rofr_deadline
from datagen.reference_dates import us_holidays
from datagen.scenarios import build_scenarios


def rules(**changes):
    values = {
        "rofr_exists":True,"rofr_period_days":30,"rofr_period_unit":"calendar",
        "notice_deemed_received":"same_day","roll_forward_if_non_business_day":True,
        "deemed_waiver_on_expiry":True,"assignment_allowed":False,"assignment_extra_days":0,
        "closing_window_days":30,"closing_window_unit":"calendar","board_consent_required":False,
        "legal_opinion_required":False,"blackout_windows":[],"rules_status":"VERIFIED",
    }
    values.update(changes)
    return load_rules("I-01").model_copy(update=values)


def test_30_calendar_days_cross_month_boundary():
    assert add_days(date(2026,1,20),30,"calendar",set()) == date(2026,2,19)


def test_30_business_days_skip_us_holiday():
    holiday_dates=set(holidays.US(years=[2026]).keys())
    result=add_days(date(2026,11,20),30,"business",holiday_dates)
    assert result == date(2027,1,5)


def test_weekend_deadline_rolls_or_stays_by_rule():
    common={"rofr_period_days":1,"rofr_period_unit":"calendar","notice_deemed_received":"same_day"}
    assert rofr_deadline(date(2026,12,4),rules(**common),set()) == date(2026,12,7)
    assert rofr_deadline(date(2026,12,4),rules(**common,roll_forward_if_non_business_day=False),set()) == date(2026,12,5)


def test_next_business_day_receipt_from_friday():
    got=deemed_received(date(2026,11,13),"next_business_day",set())
    assert got == date(2026,11,16)


def test_assignment_extension_and_explicit_extension_add_calendar_days():
    assigned_rules=rules(assignment_extra_days=5)
    base=rofr_deadline(date(2026,1,1),assigned_rules,set())
    extended=rofr_deadline(date(2026,1,1),assigned_rules,set(),extension_days=2,assigned=True)
    assert (extended-base).days == 7


def test_closing_deadline_can_be_absent():
    assert closing_deadline(date(2026,1,1),rules(closing_window_days=None,closing_window_unit=None),set()) is None


def test_closing_deadline_does_not_apply_rofr_roll_forward():
    rule=rules(closing_window_days=1,closing_window_unit="calendar",roll_forward_if_non_business_day=True)
    assert closing_deadline(date(2026,12,4),rule,set()) == date(2026,12,5)


def test_leap_year_boundary():
    assert add_days(date(2024,2,28),1,"calendar",set()) == date(2024,2,29)
    assert add_days(date(2024,2,28),2,"calendar",set()) == date(2024,3,1)


def test_engine_matches_independent_reference_for_all_seeded_deals():
    as_of=date(2026,12,1)
    holiday_dates=us_holidays(date(2025,1,1),date(2027,12,31))
    scenarios=build_scenarios(as_of,holiday_dates)
    for item in scenarios:
        deal=item["deal"]
        if deal["stn_sent_at"] is None:
            continue
        engine=rofr_deadline(date.fromisoformat(deal["stn_sent_at"]),load_rules(deal["issuer_id"]),holiday_dates)
        oracle=reference_rofr_deadline(date.fromisoformat(deal["stn_sent_at"]),item["rules"],holiday_dates)
        assert engine == oracle, deal["deal_id"]
        if item["scenario_id"] == "S11":
            waiver = date.fromisoformat(deal["waiver_at"])
            close = closing_deadline(waiver, load_rules(deal["issuer_id"]), holiday_dates)
            oracle_close = reference_closing_deadline(waiver, item["rules"], holiday_dates)
            assert close == oracle_close
            assert close.isoformat() == item["expected_deadline"]
        else:
            assert engine.isoformat() == item["expected_deadline"]
