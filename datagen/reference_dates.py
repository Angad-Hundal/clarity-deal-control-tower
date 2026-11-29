"""Independent, deliberately straightforward deadline oracle for answer keys."""

from __future__ import annotations

from datetime import date, timedelta

import holidays


def us_holidays(start: date, end: date) -> set[date]:
    years = range(start.year, end.year + 1)
    return set(holidays.US(years=years).keys())


def is_business_day(day: date, holiday_dates: set[date]) -> bool:
    return day.weekday() < 5 and day not in holiday_dates


def next_business_day(day: date, holiday_dates: set[date]) -> date:
    while not is_business_day(day, holiday_dates):
        day += timedelta(days=1)
    return day


def add_period(start: date, amount: int, unit: str, holiday_dates: set[date]) -> date:
    result = start
    if unit == "calendar":
        result += timedelta(days=amount)
        return result
    counted = 0
    while counted < amount:
        result += timedelta(days=1)
        if is_business_day(result, holiday_dates):
            counted += 1
    return result


def rofr_deadline(
    notice_sent: date,
    rules: dict,
    holiday_dates: set[date],
    extension_days: int = 0,
    assigned: bool = False,
) -> date:
    receipt = notice_sent
    if rules["notice_deemed_received"] == "next_business_day":
        receipt = next_business_day(receipt + timedelta(days=1), holiday_dates)
    period = rules["rofr_period_days"]
    if assigned and rules.get("assignment_allowed"):
        period += rules.get("assignment_extra_days", 0)
    period += extension_days
    due = add_period(receipt, period, rules["rofr_period_unit"], holiday_dates)
    if rules.get("roll_forward_if_non_business_day"):
        due = next_business_day(due, holiday_dates)
    return due


def closing_deadline(waiver_date: date, rules: dict, holiday_dates: set[date]) -> date | None:
    amount = rules.get("closing_window_days")
    if amount is None:
        return None
    result = add_period(waiver_date, amount, rules.get("closing_window_unit") or "calendar", holiday_dates)
    if rules.get("roll_forward_if_non_business_day"):
        result = next_business_day(result, holiday_dates)
    return result


def find_notice_date(as_of: date, days_remaining: int, rules: dict, holiday_dates: set[date]) -> date:
    """Search backwards, keeping scenario placement independent of date arithmetic."""
    for offset in range(120):
        candidate = as_of - timedelta(days=offset)
        if (rofr_deadline(candidate, rules, holiday_dates) - as_of).days == days_remaining:
            return candidate
    raise ValueError(f"No notice date within 120 days gives {days_remaining} days remaining")
