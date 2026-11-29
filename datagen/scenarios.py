"""Seeded scenario builders for the detection answer key."""

from __future__ import annotations

from datetime import date, timedelta

from datagen.issuers import ISSUERS, expected_rule_values
from datagen.reference_dates import add_period, find_notice_date, rofr_deadline

SCENARIO_COUNTS = {
    "S01": 3, "S02": 2, "S03": 3, "S04": 3, "S05": 2, "S06": 2,
    "S07": 2, "S08": 3, "S09": 3, "S10": 3, "S11": 2, "S12": 3,
    "S13": 25, "S14": 2, "S15": 2, "S16": 2, "S17": 2,
}


def _business_days_back(as_of: date, count: int) -> date:
    cursor = as_of
    while count:
        cursor -= timedelta(days=1)
        if cursor.weekday() < 5:
            count -= 1
    return cursor


def _builder(scenario_id: str):
    def build(index: int, as_of: date, holiday_dates: set[date]) -> dict:
        issuer = ISSUERS[(index * 3 + int(scenario_id[1:])) % len(ISSUERS)]
        if scenario_id == "S15":
            issuer = ISSUERS[8]
        if scenario_id == "S11":
            issuer = ISSUERS[7]
        if scenario_id == "S07":
            issuer = ISSUERS[11]
        if scenario_id in {"S01","S02"}:
            issuer = ISSUERS[0]
        if scenario_id == "S16":
            issuer = ISSUERS[0]
        if scenario_id == "S08":
            issuer = [ISSUERS[9],ISSUERS[2],ISSUERS[1]][index]
        if issuer["issuer_id"] == "I-09" and scenario_id != "S15":
            issuer = ISSUERS[0]
        if scenario_id not in {"S07","S08","S15","S16","S11"} and issuer["rofr_exercise_history_count"]:
            issuer = [ISSUERS[0],ISSUERS[3],ISSUERS[7]][index % 3]
        rules = expected_rule_values(issuer)
        deal_id = f"D-{scenario_id[1:]}-{index + 1:03d}"
        days_to_deadline = {"S01": 2, "S02": 2}.get(scenario_id)
        if days_to_deadline is not None:
            notice_date = find_notice_date(as_of, days_to_deadline, rules, holiday_dates)
            deadline = rofr_deadline(notice_date, rules, holiday_dates)
        elif scenario_id == "S16":
            notice_date = next(
                as_of - timedelta(days=offset)
                for offset in range(120)
                if (raw_due := add_period(as_of - timedelta(days=offset), rules["rofr_period_days"], rules["rofr_period_unit"], holiday_dates)) >= as_of
                and (raw_due.weekday() >= 5 or raw_due in holiday_dates)
                and (rofr_deadline(as_of - timedelta(days=offset), rules, holiday_dates) - as_of).days <= 14
            )
            deadline = rofr_deadline(notice_date, rules, holiday_dates)
        else:
            notice_date = as_of - timedelta(days=12)
            deadline = rofr_deadline(notice_date, rules, holiday_dates)
        stage = "ROFR_PENDING"
        stage_entered = notice_date
        stn_sent = notice_date
        stn_received = notice_date
        waiver_at = None
        flags: list[str] = []
        tier = "LOW"
        expected_deadline = deadline.isoformat()
        checklist: list[dict] = []
        events: list[dict] = []
        if scenario_id in {"S01", "S02"}:
            flags = ["R01"] + (["R03"] if scenario_id == "S02" else [])
            tier = "CRITICAL"
            stage_entered = as_of - timedelta(days=3)
        elif scenario_id == "S03":
            stn_sent = as_of - timedelta(days=14)
            stn_received = stn_sent
            notice_date = stn_sent
            deadline = rofr_deadline(notice_date, rules, holiday_dates)
            expected_deadline = deadline.isoformat()
            flags, tier = ["R04"], "MEDIUM"
        elif scenario_id == "S04":
            stage, stage_entered = "STA_DRAFTED", as_of - timedelta(days=1)
            flags, tier = ["R03"], "HIGH"
            checklist = [{"item_key":"seller_kyc","status":"MISSING"},{"item_key":"seller_wire_instructions","status":"MISSING"}]
        elif scenario_id == "S05":
            flags, tier = ["R07"], "HIGH"
        elif scenario_id == "S06":
            stage, stage_entered = "ROFR_EXERCISED", as_of - timedelta(days=1)
            events = [{"occurred_at":(as_of - timedelta(days=1)).isoformat(),"direction":"INBOUND","channel":"email","counterparty_role":"issuer","subject":"ROFR election","body":"The Company elects to purchase all noticed shares under its right of first refusal.","expected_category":"rofr_exercised","needs_human":False,"confirmed":True}]
            flags, tier = ["R12"], "CRITICAL"
        elif scenario_id == "S07":
            notice_date = as_of - timedelta(days=10)
            stn_sent = notice_date
            deadline = rofr_deadline(notice_date, rules, holiday_dates)
            expected_deadline = deadline.isoformat()
            flags, tier = ["R08"], "HIGH"
        elif scenario_id == "S08":
            flags, tier = ["R09"], "HIGH" if index % 2 else "MEDIUM"
        elif scenario_id == "S09":
            stage, stage_entered = "SIGNATURES_PENDING", as_of - timedelta(days=6)
            flags, tier = ["R10"], "MEDIUM"
            checklist = [{"item_key":"sta_signed_issuer","status":"MISSING"}]
        elif scenario_id == "S10":
            stage, stage_entered = "AGREED", as_of - timedelta(days=8)
            stn_sent = stn_received = None
            flags, tier = ["R05"], "MEDIUM"
            expected_deadline = None
        elif scenario_id == "S11":
            stage, stage_entered = "ROFR_WAIVED", as_of - timedelta(days=10)
            waiver_at = stage_entered
            deadline = as_of + timedelta(days=5)
            expected_deadline = deadline.isoformat()
            flags, tier = ["R11"], "HIGH"
        elif scenario_id == "S12":
            events = [{"occurred_at":_business_days_back(as_of, 4).isoformat(),"direction":"INBOUND","channel":"email","counterparty_role":"issuer","subject":"Information requested","body":"Please provide the updated ownership ledger and transfer form.","expected_category":"info_request"}]
            flags, tier = ["R06"], "HIGH"
        elif scenario_id == "S15":
            rules["rules_status"] = "NEEDS_REVIEW"
            # The issuer warning is represented once per issuer in the UI,
            # not duplicated as an alarm on every healthy deal.
            flags, tier = [], "LOW"
        elif scenario_id == "S16":
            flags, tier = ["R01"], "MEDIUM"
            stage_entered = as_of - timedelta(days=3)
        if scenario_id == "S13":
            flags, tier = [], "LOW"
            stage = "SIGNATURES_PENDING" if index % 3 == 0 else "ROFR_PENDING"
            stage_entered = as_of - timedelta(days=1)
            if stage == "ROFR_PENDING":
                wanted = 20 + index % 15
                try:
                    notice_date = find_notice_date(as_of, wanted, rules, holiday_dates)
                except ValueError:
                    # Business-day periods do not produce every calendar-day remainder.
                    notice_date = next(
                        as_of - timedelta(days=offset)
                        for offset in range(120)
                        if 15 <= (rofr_deadline(as_of - timedelta(days=offset), rules, holiday_dates) - as_of).days <= 45
                    )
                stn_sent = stn_received = notice_date
                deadline = rofr_deadline(notice_date, rules, holiday_dates)
                expected_deadline = deadline.isoformat()
        if scenario_id == "S14":
            flags, tier = [], "LOW"
        if scenario_id in {"S13", "S14"}:
            # Their recent issuer acknowledgement prevents accidental silence flags.
            events = []
        if scenario_id not in {"S03", "S12"}:
            events.append({"occurred_at":(as_of - timedelta(days=1)).isoformat(),"direction":"INBOUND","channel":"email","counterparty_role":"issuer","subject":"Receipt acknowledged","body":"We acknowledge receipt and are reviewing the transfer materials."})
        checklist += [{"item_key":"buyer_kyc","status":"RECEIVED"},{"item_key":"seller_kyc","status":"MISSING" if scenario_id == "S04" else "RECEIVED"},{"item_key":"buyer_accreditation","status":"MISSING" if scenario_id == "S02" else "RECEIVED"},{"item_key":"seller_holdings_verified","status":"RECEIVED"},{"item_key":"stn_signed_buyer","status":"RECEIVED"},{"item_key":"stn_signed_seller","status":"RECEIVED"}]
        if issuer["board_consent_required"]:
            checklist.append({"item_key":"board_consent","status":"RECEIVED"})
        if issuer["legal_opinion_required"]:
            checklist.append({"item_key":"legal_opinion","status":"RECEIVED"})
        shares=1000+index*25
        if scenario_id in {"S03","S09","S10","S16"}:
            shares=100+index*5
        elif scenario_id in {"S13","S14"}:
            shares=10+index
        elif scenario_id == "S08" and index % 2 == 0:
            shares=100+index*5
        premium=1.20 if scenario_id=="S08" and index%2==0 else (1.35 if scenario_id=="S08" else 1.0)
        return {
            "scenario_id": scenario_id, "deal": {
                "deal_id":deal_id,"issuer_id":issuer["issuer_id"],"buyer_name":f"Avery {index + 1:02d}","buyer_type":"institutional" if index % 5 == 0 and scenario_id != "S02" else "individual","seller_name":f"Jordan {index + 1:02d}","seller_type":"individual","share_class":"Common","shares":shares,"price_per_share":issuer["last_round_price"]*premium,"agreed_at":(notice_date - timedelta(days=7)).isoformat(),"stage":stage,"stage_entered_at":stage_entered.isoformat(),"stn_sent_at":stn_sent.isoformat() if stn_sent else None,"stn_received_at":stn_received.isoformat() if stn_received else None,"waiver_at":waiver_at.isoformat() if waiver_at else None,"owner":["Morgan Lee","Casey Park","Riley Shaw"][index % 3],"coordinator_notes":f"Synthetic scenario; names and facts are fictional. Name on STN: Jordan {index + 1:02d}; name on holdings record: Jordan {index + 101:03d}." if scenario_id == "S05" else "Synthetic scenario; names and facts are fictional.","shareholder_name_on_stn":f"Jordan {index + 1:02d}","shareholder_name_on_record":f"Jordan {index + 1:02d}" if scenario_id != "S05" else f"Jordan {index + 101:03d}",
            },
            "rules": rules, "checklist":checklist,"events":events,
            "expected_flags":flags,"expected_tier":tier,"expected_deadline":expected_deadline,
            "fee_at_risk":round(shares * issuer["last_round_price"] * premium * 0.03, 2),
        }
    return build


SCENARIO_BUILDERS = {scenario_id: _builder(scenario_id) for scenario_id in SCENARIO_COUNTS}


def build_scenarios(as_of: date, holiday_dates: set[date]) -> list[dict]:
    built = []
    for scenario_id, count in SCENARIO_COUNTS.items():
        for index in range(count):
            built.append(SCENARIO_BUILDERS[scenario_id](index, as_of, holiday_dates))
    return built
