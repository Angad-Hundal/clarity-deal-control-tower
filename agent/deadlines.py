"""Pure date arithmetic for ROFR and post-waiver deadlines."""

from __future__ import annotations

from datetime import date, timedelta

from agent.models import RulesValues


def add_days(start: date, n: int, unit: str, holidays: set[date]) -> date:
    """Add calendar or business days. Day one is the day after ``start``."""
    if n < 0:
        raise ValueError("n must be >= 0")
    if unit == "calendar":
        return start + timedelta(days=n)
    if unit != "business":
        raise ValueError("unit must be 'calendar' or 'business'")
    result = start
    counted = 0
    while counted < n:
        result += timedelta(days=1)
        if result.weekday() < 5 and result not in holidays:
            counted += 1
    return result


def roll_forward(day: date, holidays: set[date]) -> date:
    while day.weekday() >= 5 or day in holidays:
        day += timedelta(days=1)
    return day


def deemed_received(sent: date, rule: str, holidays: set[date]) -> date:
    if rule == "same_day":
        return sent
    if rule == "next_business_day":
        return roll_forward(sent + timedelta(days=1), holidays)
    raise ValueError(f"unsupported notice receipt rule: {rule!r}")


def rofr_deadline(
    notice_sent: date,
    rules: RulesValues,
    holidays: set[date],
    extension_days: int = 0,
    assigned: bool = False,
) -> date:
    if not rules.rofr_exists or rules.rofr_period_days is None or rules.rofr_period_unit is None or rules.notice_deemed_received is None:
        raise ValueError("ROFR deadline requires complete, existing ROFR rules")
    if extension_days < 0:
        raise ValueError("extension_days must be >= 0")
    received = deemed_received(notice_sent, rules.notice_deemed_received, holidays)
    end = add_days(received, rules.rofr_period_days, rules.rofr_period_unit, holidays)
    if assigned and rules.assignment_extra_days:
        end = add_days(end, rules.assignment_extra_days, "calendar", holidays)
    if extension_days:
        end = add_days(end, extension_days, "calendar", holidays)
    if rules.roll_forward_if_non_business_day:
        end = roll_forward(end, holidays)
    return end


def closing_deadline(waiver_date: date, rules: RulesValues, holidays: set[date]) -> date | None:
    if rules.closing_window_days is None:
        return None
    if rules.closing_window_unit is None:
        raise ValueError("closing window unit is required when its duration is set")
    return add_days(waiver_date, rules.closing_window_days, rules.closing_window_unit, holidays)
