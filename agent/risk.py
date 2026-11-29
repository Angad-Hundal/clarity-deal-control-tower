"""Deterministic risk rules, scoring, and deal ranking."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from agent.checklist import missing_items
from agent.config import RISK_THRESHOLDS, STAGE_STALL_DAYS, settings
from agent.models import DealContext, Flag


def _day(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _flag(ctx: DealContext, rule_id: str, severity: str, weight: int, **details) -> Flag:
    return Flag(deal_id=ctx.deal["deal_id"], rule_id=rule_id, severity=severity, weight=weight, details=details)


def rule_r01(ctx: DealContext) -> Flag | None:
    cfg = RISK_THRESHOLDS["R01"]
    if ctx.deal.get("stage") != "ROFR_PENDING" or ctx.rofr_deadline is None:
        return None
    days = (ctx.rofr_deadline - ctx.as_of).days
    if days < 0:
        return None
    for band in cfg["bands"]:
        if days <= band["max_days"]:
            return _flag(ctx,"R01",band["severity"],band["weight"],days_remaining=days,deadline=ctx.rofr_deadline.isoformat())
    return None


def rule_r02(ctx: DealContext) -> Flag | None:
    if ctx.deal.get("stage") != "ROFR_PENDING" or ctx.rofr_deadline is None:
        return None
    if ctx.as_of <= ctx.rofr_deadline:
        return None
    if any(ctx.deal.get(key) for key in ("waiver_at", "rofr_exercised_at", "deemed_waiver_confirmed_at")):
        return None
    if ctx.deal.get("stage") in {"ROFR_WAIVED", "ROFR_EXPIRED_DEEMED_WAIVED", "ROFR_EXERCISED"}:
        return None
    cfg = RISK_THRESHOLDS["R02"]
    return _flag(ctx,"R02",cfg["severity"],cfg["weight"],deadline=ctx.rofr_deadline.isoformat(),days_overdue=(ctx.as_of-ctx.rofr_deadline).days)


def rule_r03(ctx: DealContext) -> Flag | None:
    missing = missing_items(ctx.deal,ctx.checklist,ctx.rules,ctx.as_of)
    if not missing:
        return None
    cfg = RISK_THRESHOLDS["R03"]
    weight = min(cfg["weight_cap"],cfg["base_weight"]+cfg["per_item"]*len(missing))
    near = ctx.rofr_deadline is not None and (ctx.rofr_deadline-ctx.as_of).days <= cfg["near_deadline_days"]
    if near:
        weight = min(100,weight+cfg["near_deadline_bonus"])
    severity = cfg["near_deadline_severity"] if near else cfg["severity"]
    return _flag(ctx,"R03",severity,weight,missing_items=missing,count=len(missing),deadline_near=near)


def rule_r04(ctx: DealContext) -> Flag | None:
    sent = _day(ctx.deal.get("stn_sent_at"))
    if sent is None:
        return None
    issuer_reply = any(
        event.get("direction") == "INBOUND"
        and event.get("counterparty_role") == "issuer"
        and (_day(event.get("occurred_at")) or date.min) >= sent
        for event in ctx.events
    )
    if issuer_reply:
        return None
    silent_days = (ctx.as_of-sent).days
    cfg = RISK_THRESHOLDS["R04"]
    if silent_days >= cfg["silent_days"]:
        return _flag(ctx,"R04",cfg["silent_severity"],cfg["silent_weight"],silent_days=silent_days)
    window_days = (ctx.rofr_deadline-sent).days if ctx.rofr_deadline else None
    fraction = silent_days/window_days if window_days and window_days > 0 else 0
    if silent_days >= cfg["partial_days"] and fraction >= cfg["partial_window_fraction"]:
        return _flag(ctx,"R04",cfg["partial_severity"],cfg["partial_weight"],silent_days=silent_days,window_elapsed_fraction=round(fraction,3))
    return None


def rule_r05(ctx: DealContext) -> Flag | None:
    stage = ctx.deal.get("stage")
    limit = STAGE_STALL_DAYS.get(stage)
    entered = _day(ctx.deal.get("stage_entered_at"))
    if limit is None or entered is None:
        return None
    days = (ctx.as_of-entered).days
    if days <= limit:
        return None
    cfg = RISK_THRESHOLDS["R05"]
    return _flag(ctx,"R05",cfg["severity"],cfg["weight"],stage=stage,days_in_stage=days,threshold_days=limit)


def _category(event: dict) -> str | None:
    classification = event.get("classification")
    if isinstance(classification, dict):
        return classification.get("category")
    return classification if isinstance(classification,str) else None


def _business_days_between(start: date, end: date, holidays: set[date]) -> int:
    days = 0
    cursor = start
    while cursor < end:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5 and cursor not in holidays:
            days += 1
    return days


def rule_r06(ctx: DealContext) -> Flag | None:
    cfg = RISK_THRESHOLDS["R06"]
    requests = [event for event in ctx.events if event.get("direction")=="INBOUND" and _category(event)==cfg["category"]]
    for request in requests:
        occurred = _day(request.get("occurred_at"))
        if occurred is None:
            continue
        replied = any(
            event.get("direction")=="OUTBOUND"
            and (_day(event.get("occurred_at")) or date.min) >= occurred
            and (_day(event.get("occurred_at")) or date.max) <= ctx.as_of
            for event in ctx.events
        )
        if replied:
            continue
        elapsed = _business_days_between(occurred,ctx.as_of,ctx.holidays)
        if elapsed > cfg["unanswered_business_days"]:
            return _flag(ctx,"R06",cfg["severity"],cfg["weight"],event_id=request.get("event_id"),business_days_unanswered=elapsed)
    return None


def _mismatch_pairs(deal: dict) -> list[tuple[str, object, object]]:
    groups = (
        ("name",(deal.get("name_on_stn"),deal.get("shareholder_name_on_stn"),deal.get("name_on_record"),deal.get("shareholder_name_on_record"),deal.get("seller_name"))),
        ("share_class",(deal.get("share_class_on_stn"),deal.get("share_class_on_record"),deal.get("holdings_share_class"),deal.get("share_class"))),
        ("shares",(deal.get("shares_on_stn"),deal.get("shares_on_record"),deal.get("holdings_shares"),deal.get("shares"))),
    )
    mismatches=[]
    for field,raw_values in groups:
        values=[value for value in raw_values if value is not None]
        if len({str(value).strip().casefold() for value in values}) > 1:
            mismatches.append((field,values[0],values[-1]))
    return mismatches


def rule_r07(ctx: DealContext) -> Flag | None:
    mismatches = _mismatch_pairs(ctx.deal)
    if not mismatches:
        return None
    cfg = RISK_THRESHOLDS["R07"]
    return _flag(ctx,"R07",cfg["severity"],cfg["weight"],mismatches=[{"field":field,"stn":left,"record":right} for field,left,right in mismatches])


def rule_r08(ctx: DealContext) -> Flag | None:
    cfg = RISK_THRESHOLDS["R08"]
    for start,end in ctx.rules.blackout_windows:
        days_before=(start-ctx.as_of).days
        if start <= ctx.as_of <= end or 0 < days_before <= cfg["lookahead_days"]:
            return _flag(ctx,"R08",cfg["severity"],cfg["weight"],window_start=start.isoformat(),window_end=end.isoformat(),days_to_window=max(0,days_before))
    return None


def rule_r09(ctx: DealContext) -> Flag | None:
    last_price=ctx.issuer.get("last_round_price")
    price=ctx.deal.get("price_per_share")
    if not last_price or not price or last_price <= 0:
        return None
    premium=price/last_price-1
    cfg=RISK_THRESHOLDS["R09"]
    history=int(ctx.issuer.get("rofr_exercise_history_count") or 0)
    if premium < cfg["premium_medium"] and history < cfg["history_count_min"]:
        return None
    high=premium >= cfg["premium_high"]
    severity=cfg["high_severity"] if high else cfg["medium_severity"]
    weight=cfg["high_weight"] if high else cfg["medium_weight"]
    return _flag(ctx,"R09",severity,weight,premium=round(premium,4),last_round_price=last_price,offer_price=price,exercise_history_count=history)


def rule_r10(ctx: DealContext) -> Flag | None:
    if ctx.deal.get("stage") not in {"SIGNATURES_PENDING","FUNDS_PENDING"}:
        return None
    entered=_day(ctx.deal.get("stage_entered_at"))
    if entered is None:
        return None
    statuses={row.get("item_key"):row.get("status") for row in ctx.checklist}
    missing=[key for key in ("sta_signed_buyer","sta_signed_seller","sta_signed_issuer") if statuses.get(key)!="RECEIVED"]
    if not missing:
        return None
    days=(ctx.as_of-entered).days
    cfg=RISK_THRESHOLDS["R10"]
    if days < cfg["outstanding_days"]:
        return None
    return _flag(ctx,"R10",cfg["severity"],cfg["weight"],missing_signatures=missing,days_outstanding=days)


def rule_r11(ctx: DealContext) -> Flag | None:
    if ctx.closing_deadline is None:
        return None
    remaining=(ctx.closing_deadline-ctx.as_of).days
    cfg=RISK_THRESHOLDS["R11"]
    if remaining <= cfg["high_max_days"]:
        return _flag(ctx,"R11",cfg["high_severity"],cfg["high_weight"],days_remaining=remaining,deadline=ctx.closing_deadline.isoformat())
    if remaining <= cfg["medium_max_days"]:
        return _flag(ctx,"R11",cfg["medium_severity"],cfg["medium_weight"],days_remaining=remaining,deadline=ctx.closing_deadline.isoformat())
    return None


def rule_r12(ctx: DealContext) -> Flag | None:
    for event in ctx.events:
        classification=event.get("classification")
        if _category(event)!="rofr_exercised":
            continue
        confirmed = event.get("confirmed") is True or (
            isinstance(classification, dict) and classification.get("confirmed") is True
        )
        if not confirmed:
            continue
        cfg=RISK_THRESHOLDS["R12"]
        return _flag(ctx,"R12",cfg["severity"],cfg["weight"],event_id=event.get("event_id"),occurred_at=str(event.get("occurred_at")))
    return None


def rule_r13(ctx: DealContext) -> Flag | None:
    cfg=RISK_THRESHOLDS["R13"]
    required_missing=ctx.rules.rofr_exists and any(value is None for value in (ctx.rules.rofr_period_days,ctx.rules.rofr_period_unit,ctx.rules.notice_deemed_received))
    if required_missing:
        return _flag(ctx,"R13",cfg["missing_required_severity"],cfg["weight"],rules_status=ctx.rules.rules_status,missing_required_fields=[name for name in ("rofr_period_days","rofr_period_unit","notice_deemed_received") if getattr(ctx.rules,name) is None])
    # Complete but unverified rules are surfaced once per issuer in the UI.
    # Keep deal-level R13 for missing deadline-critical rules only.
    return None


RULES = (rule_r01,rule_r02,rule_r03,rule_r04,rule_r05,rule_r06,rule_r07,rule_r08,rule_r09,rule_r10,rule_r11,rule_r12,rule_r13)


def evaluate_deal(ctx: DealContext) -> list[Flag]:
    if ctx.deal.get("stage") == "ROFR_EXERCISED":
        # Exercise ends this buyer's transfer path. Keep the confirmed election
        # alert visible while suppressing document, deadline, and stall rules.
        flag = rule_r12(ctx)
        return [flag] if flag is not None else []
    return [flag for evaluator in RULES if (flag:=evaluator(ctx)) is not None]


def risk_score(flags: list[Flag]) -> float:
    decay=RISK_THRESHOLDS["scoring"]["decay"]
    weights=sorted((flag.weight for flag in flags),reverse=True)
    return min(100.0,sum(weight*decay[min(index,len(decay)-1)] for index,weight in enumerate(weights)))


def exposure_score(fee_at_risk: float, max_fee_in_book: float) -> float:
    if fee_at_risk <= 0 or max_fee_in_book <= 0:
        return 0.0
    return min(100.0,100.0*math.log10(1+fee_at_risk)/math.log10(1+max_fee_in_book))


def tier_for(score: float, flags: list[Flag]) -> str:
    cfg=RISK_THRESHOLDS["scoring"]
    if cfg["critical_flag_overrides_tier"] and any(flag.severity=="CRITICAL" for flag in flags):
        return "CRITICAL"
    if score >= cfg["tier_critical_min"]:
        return "CRITICAL"
    if score >= cfg["tier_high_min"]:
        return "HIGH"
    if score >= cfg["tier_medium_min"]:
        return "MEDIUM"
    return "LOW"


def rank_deals(contexts: list[DealContext]) -> list[dict]:
    evaluations=[(ctx,evaluate_deal(ctx)) for ctx in contexts]
    fee_by_deal={ctx.deal["deal_id"]:float(ctx.deal.get("deal_value") or 0)*settings.default_fee_rate for ctx,_ in evaluations}
    max_fee=max(fee_by_deal.values(),default=0.0)
    rows=[]
    for ctx,flags in evaluations:
        risk=risk_score(flags)
        exposure=exposure_score(fee_by_deal[ctx.deal["deal_id"]],max_fee)
        priority=RISK_THRESHOLDS["scoring"]["risk_weight"]*risk+RISK_THRESHOLDS["scoring"]["exposure_weight"]*exposure
        rows.append({"deal_id":ctx.deal["deal_id"],"risk_score":risk,"exposure_score":exposure,"priority_score":priority,"tier":tier_for(priority,flags),"flags":flags,"rofr_deadline":ctx.rofr_deadline,"deal_value":float(ctx.deal.get("deal_value") or 0),"fee_at_risk":fee_by_deal[ctx.deal["deal_id"]]})
    rows.sort(key=lambda row:(-row["priority_score"],row["rofr_deadline"] or date.max,-row["deal_value"],row["deal_id"]))
    return rows
