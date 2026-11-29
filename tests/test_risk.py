"""R01–R13 boundary, scoring, and ranking checks."""

from datetime import date, timedelta

from agent.answer_key_rules import load_rules
from agent.models import DealContext, Flag
from agent.risk import (
    RULES,
    evaluate_deal,
    exposure_score,
    rank_deals,
    risk_score,
    tier_for,
)

AS_OF=date(2026,12,1)


def context(**updates):
    deal={"deal_id":"D-TEST","stage":"ROFR_PENDING","stage_entered_at":AS_OF.isoformat(),"stn_sent_at":(AS_OF-timedelta(days=1)).isoformat(),"buyer_type":"institutional","seller_type":"entity","shares":100,"price_per_share":10,"deal_value":1000}
    issuer={"issuer_id":"I-01","last_round_price":10,"rofr_exercise_history_count":0}
    rules=load_rules("I-01")
    checklist=[]
    events=[]
    deadline=AS_OF+timedelta(days=20)
    close=None
    values={"deal":deal,"issuer":issuer,"rules":rules,"checklist":checklist,"events":events,"as_of":AS_OF,"holidays":set(),"rofr_deadline":deadline,"closing_deadline":close}
    for key,value in updates.items():
        if key=="deal": deal.update(value)
        elif key=="issuer": issuer.update(value)
        elif key=="rules": rules=rules.model_copy(update=value)
        elif key=="checklist": checklist.extend(value)
        elif key=="events": events.extend(value)
        else: values[key]=value
    values.update(deal=deal,issuer=issuer,rules=rules,checklist=checklist,events=events)
    return DealContext(**values)


def _rule(ctx, rule_id):
    return next((flag for flag in evaluate_deal(ctx) if flag.rule_id==rule_id),None)


def test_r01_deadline_bands_and_excludes_past_due():
    assert _rule(context(rofr_deadline=AS_OF+timedelta(days=3)),"R01").severity=="CRITICAL"
    assert _rule(context(rofr_deadline=AS_OF+timedelta(days=7)),"R01").severity=="HIGH"
    assert _rule(context(rofr_deadline=AS_OF+timedelta(days=14)),"R01").severity=="MEDIUM"
    assert _rule(context(rofr_deadline=AS_OF+timedelta(days=15)),"R01") is None
    assert _rule(context(rofr_deadline=AS_OF-timedelta(days=1)),"R01") is None
    assert _rule(context(rofr_deadline=AS_OF-timedelta(days=1)),"R02") is not None


def test_r03_counts_missing_items_and_adds_near_deadline_bonus():
    received=[{"item_key":key,"status":"RECEIVED"} for key in ("seller_holdings_verified","stn_signed_buyer","stn_signed_seller")]
    c=context(rofr_deadline=AS_OF+timedelta(days=7),checklist=received+[{"item_key":"buyer_kyc","status":"MISSING"},{"item_key":"seller_kyc","status":"MISSING"}])
    flag=_rule(c,"R03")
    assert flag.weight==35 and flag.severity=="HIGH" and flag.details["count"]==2


def test_r04_silence_at_ten_days_and_partial_window_boundary():
    c=context(deal={"stn_sent_at":(AS_OF-timedelta(days=10)).isoformat()},rofr_deadline=AS_OF+timedelta(days=20))
    assert _rule(c,"R04").weight==20
    partial=context(deal={"stn_sent_at":(AS_OF-timedelta(days=8)).isoformat()},rofr_deadline=AS_OF+timedelta(days=8))
    assert _rule(partial,"R04").weight==12
    replied=context(events=[{"direction":"INBOUND","counterparty_role":"issuer","occurred_at":AS_OF.isoformat()}])
    assert _rule(replied,"R04") is None
    before_stn=context(events=[{"direction":"INBOUND","counterparty_role":"issuer","occurred_at":(AS_OF-timedelta(days=12)).isoformat()}],deal={"stn_sent_at":(AS_OF-timedelta(days=10)).isoformat()})
    assert _rule(before_stn,"R04").weight==20


def test_r05_stage_stall_is_strictly_greater_than_threshold():
    assert _rule(context(deal={"stage":"AGREED","stage_entered_at":(AS_OF-timedelta(days=3)).isoformat()}),"R05") is None
    assert _rule(context(deal={"stage":"AGREED","stage_entered_at":(AS_OF-timedelta(days=4)).isoformat()}),"R05") is not None


def test_r06_requires_more_than_two_business_days_without_reply():
    monday=date(2026,11,30)
    req={"event_id":"E-Q","occurred_at":monday.isoformat(),"direction":"INBOUND","classification":"info_request"}
    assert _rule(context(as_of=date(2026,12,2),events=[req]),"R06") is None
    assert _rule(context(as_of=date(2026,12,3),events=[req]),"R06") is not None
    reply={"direction":"OUTBOUND","occurred_at":date(2026,12,2).isoformat()}
    assert _rule(context(as_of=date(2026,12,3),events=[req,reply]),"R06") is None


def test_r07_mismatch_and_r08_blackout():
    assert _rule(context(deal={"name_on_stn":"Jordan A","name_on_record":"Jordan B"}),"R07") is not None
    blackout=context(rules={"blackout_windows":[(AS_OF+timedelta(days=7),AS_OF+timedelta(days=12))]})
    assert _rule(blackout,"R08") is not None
    current=context(rules={"blackout_windows":[(AS_OF-timedelta(days=1),AS_OF+timedelta(days=1))]})
    assert _rule(current,"R08") is not None


def test_r09_needs_premium_and_issuer_exercise_history():
    assert _rule(context(deal={"price_per_share":11.5},issuer={"rofr_exercise_history_count":1}),"R09").severity=="MEDIUM"
    assert _rule(context(deal={"price_per_share":13},issuer={"rofr_exercise_history_count":1}),"R09").severity=="HIGH"
    assert _rule(context(deal={"price_per_share":13}),"R09").severity=="HIGH"


def test_r10_signature_outstanding_at_five_days():
    c=context(deal={"stage":"SIGNATURES_PENDING","stage_entered_at":(AS_OF-timedelta(days=5)).isoformat()},checklist=[{"item_key":"sta_signed_issuer","status":"MISSING"}])
    assert _rule(c,"R10") is not None


def test_r11_post_waiver_clock_bands():
    assert _rule(context(closing_deadline=AS_OF+timedelta(days=5)),"R11").severity=="HIGH"
    assert _rule(context(closing_deadline=AS_OF+timedelta(days=10)),"R11").severity=="MEDIUM"


def test_r12_reads_nested_confirmation_and_r13_only_flags_missing_deadline_rules():
    event={"event_id":"E-X","occurred_at":AS_OF.isoformat(),"classification":"rofr_exercised","confirmed":True}
    assert _rule(context(events=[event]),"R12").severity=="CRITICAL"
    nested={"event_id":"E-NESTED","occurred_at":AS_OF.isoformat(),"classification":{"category":"rofr_exercised","needs_human":False,"confirmed":True}}
    assert _rule(context(events=[nested]),"R12").severity=="CRITICAL"
    assert _rule(context(events=[{**event,"confirmed":False}]),"R12") is None
    assert _rule(context(events=[{"event_id":"D-06-001-EV-1","occurred_at":AS_OF.isoformat(),"classification":{"category":"rofr_exercised","needs_human":False}}]),"R12") is None
    assert _rule(context(rules={"rules_status":"UNVERIFIED"}),"R13") is None
    assert _rule(context(rules={"rules_status":"NEEDS_REVIEW"}),"R13") is None
    assert _rule(context(rules={"rofr_period_days":None,"rules_status":"NEEDS_REVIEW"}),"R13").severity=="HIGH"


def test_terminal_exercise_keeps_r12_and_suppresses_transfer_path_rules():
    c = context(
        deal={"stage": "ROFR_EXERCISED"},
        events=[{"event_id": "E-X", "occurred_at": AS_OF.isoformat(), "classification": {"category": "rofr_exercised", "confirmed": True}}],
        checklist=[{"item_key": "seller_tax_form", "status": "MISSING"}],
    )
    assert {flag.rule_id for flag in evaluate_deal(c)} == {"R12"}


def test_scoring_decay_caps_tiers_and_empty_flags():
    flags=[Flag(deal_id="D",rule_id=f"R{i}",severity="MEDIUM",weight=20,details={}) for i in range(7)]
    assert risk_score([])==0
    assert risk_score(flags)==20*(1+.8+.6+.4+.3+.2+.2)
    assert exposure_score(0,100)==0 and exposure_score(100,0)==0
    assert tier_for(60,[])=="CRITICAL" and tier_for(40,[])=="HIGH" and tier_for(20,[])=="MEDIUM"
    assert tier_for(10,[Flag(deal_id="D",rule_id="R12",severity="CRITICAL",weight=1,details={})])=="CRITICAL"


def test_rule_registry_covers_all_thirteen_rules():
    ctx=context()
    assert len(RULES)==13
    assert len({flag.rule_id for flag in evaluate_deal(ctx)})==len(evaluate_deal(ctx))


def test_ranking_ties_break_by_nearest_deadline_then_deal_value(monkeypatch):
    import agent.risk as risk_module

    monkeypatch.setattr(risk_module,"exposure_score",lambda fee,max_fee:10.0)
    later=context(deal={"deal_id":"D-LATER","stage":"AGREED","stage_entered_at":AS_OF.isoformat(),"deal_value":1000},rofr_deadline=AS_OF+timedelta(days=5))
    early_small=context(deal={"deal_id":"D-EARLY-SMALL","stage":"AGREED","stage_entered_at":AS_OF.isoformat(),"deal_value":1000},rofr_deadline=AS_OF+timedelta(days=2))
    early_large=context(deal={"deal_id":"D-EARLY-LARGE","stage":"AGREED","stage_entered_at":AS_OF.isoformat(),"deal_value":2000},rofr_deadline=AS_OF+timedelta(days=2))
    ranked=rank_deals([later,early_small,early_large])
    assert [row["deal_id"] for row in ranked]==["D-EARLY-LARGE","D-EARLY-SMALL","D-LATER"]
