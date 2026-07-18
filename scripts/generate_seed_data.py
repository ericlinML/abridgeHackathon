"""Assemble data/resources.json (run at build time; deterministic, no LLM calls).

Organization names, cities, and (where confirmed) addresses are real Santa Clara
County providers gathered from public directories — SAMHSA's treatment locator
and the County of Santa Clara Behavioral Health Services DMC-ODS provider
directory. Everything operational is SYNTHETIC demo data: availability claims,
verification events, transcripts, and phone numbers (555 exchange, so no real
line is printed next to a simulated transcript). The UI labels this throughout.

Event timestamps are stored as `days_ago` and materialized relative to "now" at
seed time, so `python -m src.seed --reset` always restores the exact demo state.
"""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "resources.json"

SAMHSA = "SAMHSA Treatment Locator (import)"
COUNTY_DIR = "County DMC-ODS Provider Directory (import)"
PHONE_SRC = "AI phone verification (simulated)"
EMAIL_SRC = "AI email verification (simulated)"


def imp(field, value, days_ago, source=SAMHSA):
    return {
        "field": field, "value": value, "method": "directory_import",
        "source": source, "confidence": "low", "days_ago": days_ago,
    }


def phone(field, value, days_ago, confidence="high", transcript=None):
    return {
        "field": field, "value": value, "method": "phone_simulated",
        "source": PHONE_SRC, "confidence": confidence, "days_ago": days_ago,
        "transcript": transcript,
    }


def email(field, value, days_ago, confidence="medium"):
    return {
        "field": field, "value": value, "method": "email_simulated",
        "source": EMAIL_SRC, "confidence": confidence, "days_ago": days_ago,
    }


def missed(days_ago, note):
    return {
        "field": "contact_attempt", "value": note, "method": "phone_simulated",
        "outcome": "no_answer", "source": PHONE_SRC, "confidence": "low",
        "days_ago": days_ago,
    }


def generic_sim(name):
    return {
        "outcome": "answered",
        "transcript": (
            f"Thank you for calling {name}. — Hi, I'm calling to confirm current "
            "availability. — Yes, we're accepting new clients right now; intake "
            "starts with a phone screening during business hours. — Thanks, and "
            "are your listed hours still accurate? — They are. — Appreciate it."
        ),
        "fields": {
            "accepting_new_patients": "true",
            "intake_hours": "Mon–Fri 9:00 AM–5:00 PM",
            "va_community_care": "unknown — ask billing office",
        },
    }


KAISER_TRANSCRIPT = (
    "Kaiser Permanente San Jose, Addiction Medicine and Recovery Services intake "
    "line. — Hi, I'm calling to confirm whether you're accepting new patients for "
    "medication treatment for opioid use disorder. — We are. We had paused new "
    "intakes earlier this summer, but we reopened last week. New-patient "
    "appointments are scheduled Monday through Friday, 8:30 to 11:30 AM. — Do you "
    "accept VA Community Care referrals? — Yes, with a current authorization "
    "number from the VA; have the referring provider include it. — Thank you."
)

PSAP_TRANSCRIPT = (
    "Perinatal Substance Abuse Program, good morning. — Hi, I'm confirming your "
    "current intake hours. — Intake screenings are Monday, Wednesday, and Friday, "
    "7:00 to 9:00 AM, here at Enborg Lane. The older weekday schedule on the "
    "county site hasn't been updated yet. — And are you accepting new patients? — "
    "Yes — pregnant and postpartum patients are prioritized and usually start "
    "same-week. — Thank you."
)

SSH_TRANSCRIPT = (
    "Support Systems Homes admissions, this is the 24-hour line. — Hi, calling to "
    "check current availability for detox and residential. — We have two detox "
    "beds open as of this morning, and residential has about a three-day wait. — "
    "Do you take VA Community Care? — Yes, we're in-network for VA Community "
    "Care, and we take Drug Medi-Cal. — Best way to send a referral? — Fax or the "
    "admissions email, any time — this line is staffed around the clock."
)

NEWLIFE_TRANSCRIPT = (
    "New Life Recovery Centers. — Hi, I'm confirming whether you're accepting new "
    "admissions. — We're running a waitlist right now — roughly two weeks for "
    "residential. Detox referrals we can sometimes take sooner with a medical "
    "clearance. — Are you still taking VA Community Care? — Our VA contract is in "
    "recredentialing, so not at this moment — Drug Medi-Cal and private pay are "
    "fine. — Thanks."
)


def org(name, category, address, city, phone_num, services, cadence_days, history,
        populations=None, insurance=None, website="", sim=None):
    return {
        "name": name,
        "category": category,
        "address": address,
        "city": city,
        "phone": phone_num,
        "website": website,
        "services": services,
        "populations": populations or ["adults"],
        "insurance": insurance or ["Drug Medi-Cal"],
        "cadence_days": cadence_days,
        "history": history,
        "sim_outreach": sim or generic_sim(name),
    }


# --- The demo seven (the only resources tagged with MOUD services) ------------

DEMO_SEVEN = [
    # 3 fresh
    org(
        "Central Valley Clinic (County of Santa Clara BHSD)", "OTP",
        "2425 Enborg Lane", "San Jose", "(408) 555-0111",
        ["methadone", "buprenorphine", "naltrexone", "counseling"], 7,
        [
            imp("accepting_new_patients", "true", 220, COUNTY_DIR),
            imp("intake_hours", "Mon–Fri 7:30–10:30 AM", 220, COUNTY_DIR),
            phone("accepting_new_patients", "true", 17),
            phone("accepting_new_patients", "true", 10),
            phone("accepting_new_patients", "true", 3),
            phone("intake_hours", "Mon–Fri 7:30–10:30 AM", 3),
            phone("va_community_care", "confirmed", 3),
        ],
        populations=["adults", "veterans", "perinatal", "co_occurring"],
        insurance=["Drug Medi-Cal", "VA Community Care"],
        website="bhsd.santaclaracounty.gov",
    ),
    org(
        "Alexian Health Clinic (County of Santa Clara BHSD)", "OTP",
        "2101 Alexian Drive, Suites A & B", "San Jose", "(408) 555-0112",
        ["methadone", "buprenorphine", "naltrexone", "counseling"], 7,
        [
            imp("accepting_new_patients", "true", 200, COUNTY_DIR),
            phone("accepting_new_patients", "true", 11),
            phone("accepting_new_patients", "true", 4),
            phone("intake_hours", "Mon–Fri 6:30–10:00 AM", 4),
            phone("va_community_care", "confirmed", 4),
        ],
        populations=["adults", "veterans", "non_english_languages"],
        insurance=["Drug Medi-Cal", "VA Community Care"],
        website="bhsd.santaclaracounty.gov",
    ),
    org(
        "VA Palo Alto — Addiction Treatment Services", "outpatient",
        "3801 Miranda Avenue", "Palo Alto", "(650) 555-0113",
        ["buprenorphine", "naltrexone", "outpatient_SUD", "counseling"], 30,
        [
            imp("accepting_new_patients", "true", 300, "VA facility directory (import)"),
            phone("accepting_new_patients", "true", 8),
            phone("intake_hours", "Mon–Fri 8:00 AM–4:30 PM", 8),
            phone("va_community_care", "n/a — VA direct care", 8),
        ],
        populations=["veterans"],
        insurance=["VA (direct care)"],
        website="va.gov/palo-alto-health-care",
    ),
    # 2 conflicting
    org(
        "Kaiser Permanente San Jose — Addiction Medicine & Recovery Services",
        "outpatient",
        "275 Hospital Parkway, Suite 370", "San Jose", "(408) 555-0114",
        ["buprenorphine", "naltrexone", "outpatient_SUD", "IOP"], 30,
        [
            imp("accepting_new_patients", "true", 45),
            email("accepting_new_patients", "false — new intakes paused", 12),
        ],
        populations=["adults", "veterans"],
        insurance=["Kaiser plan members", "VA Community Care"],
        sim={
            "outcome": "answered",
            "transcript": KAISER_TRANSCRIPT,
            "fields": {
                "accepting_new_patients": "true — intakes reopened",
                "intake_hours": "Mon–Fri 8:30–11:30 AM (new-patient appointments)",
                "va_community_care": "confirmed — VA authorization number required",
            },
        },
    ),
    org(
        "Perinatal Substance Abuse Program (County of Santa Clara BHSD)", "OTP",
        "2425 Enborg Lane", "San Jose", "(408) 555-0115",
        ["methadone", "buprenorphine", "counseling"], 7,
        [
            imp("accepting_new_patients", "true", 90, COUNTY_DIR),
            imp("intake_hours", "Mon–Fri 8:00–11:00 AM", 90, COUNTY_DIR),
            email("intake_hours", "Tue/Thu 1:00–3:00 PM", 11),
        ],
        populations=["perinatal", "women"],
        insurance=["Drug Medi-Cal"],
        website="bhsd.santaclaracounty.gov",
        sim={
            "outcome": "answered",
            "transcript": PSAP_TRANSCRIPT,
            "fields": {
                "accepting_new_patients": (
                    "true — priority admission for pregnant and postpartum patients"
                ),
                "intake_hours": "Mon/Wed/Fri 7:00–9:00 AM",
                "va_community_care": "no — Drug Medi-Cal only",
            },
        },
    ),
    # 2 overdue
    org(
        "Support Systems Homes — Detox & Residential", "residential",
        "264 N. Morrison Avenue", "San Jose", "(408) 555-0116",
        ["residential", "detox", "buprenorphine", "naltrexone"], 7,
        [
            imp("accepting_new_patients", "true", 180),
            phone("accepting_new_patients", "true", 40),
            phone("intake_hours", "24/7 admissions line", 40),
            phone("va_community_care", "confirmed", 40),
            missed(10, "Two call attempts, no answer; voicemail full"),
        ],
        populations=["adults", "veterans"],
        insurance=["Drug Medi-Cal", "VA Community Care", "private"],
        website="supportsystemshomes.org",
        sim={
            "outcome": "answered",
            "transcript": SSH_TRANSCRIPT,
            "fields": {
                "accepting_new_patients": (
                    "true — 2 detox beds open; ~3-day wait for residential"
                ),
                "intake_hours": "24/7 admissions line",
                "va_community_care": "confirmed",
            },
        },
    ),
    org(
        "New Life Recovery Centers", "residential",
        "San Jose (address in county provider directory)", "San Jose",
        "(408) 555-0117",
        ["residential", "detox", "buprenorphine"], 7,
        [
            imp("accepting_new_patients", "true", 120),
            phone("accepting_new_patients", "true", 65),
        ],
        populations=["adults"],
        insurance=["Drug Medi-Cal", "private"],
        sim={
            "outcome": "answered",
            "transcript": NEWLIFE_TRANSCRIPT,
            "fields": {
                "accepting_new_patients": (
                    "waitlist — approximately 2 weeks for residential"
                ),
                "intake_hours": "Mon–Fri 9:00 AM–5:00 PM intake screening",
                "va_community_care": "paused — recredentialing in progress",
            },
        },
    ),
]


def fresh_bg(days_ago):
    return [
        imp("accepting_new_patients", "true", 200),
        phone("accepting_new_patients", "true", days_ago),
    ]


def stale_bg(days_ago, source=SAMHSA):
    return [imp("accepting_new_patients", "true", days_ago, source)]


BACKGROUND = [
    org("HealthRIGHT 360 — Adult Substance Abuse Treatment Services",
        "outpatient", "San Jose (see provider directory)", "San Jose",
        "(408) 555-0121", ["outpatient_SUD", "IOP", "counseling"], 30,
        fresh_bg(12), website="healthright360.org"),
    org("HealthRIGHT 360 — Asian American Recovery Services", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0122",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(18),
        populations=["adults", "non_english_languages"], website="healthright360.org"),
    org("AACI Behavioral Health", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0123",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(15),
        populations=["adults", "non_english_languages"], website="aaci.org"),
    org("Ujima Adult and Family Services", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0124",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(20)),
    org("Momentum for Health — Eastside Outpatient", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0125",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(9),
        populations=["adults", "co_occurring"], website="momentumforhealth.org"),
    org("Gardner Health Services", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0126",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(24)),
    org("Alum Rock Counseling Center", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0127",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(14),
        populations=["youth"]),
    org("Advent Group Ministries", "outpatient",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0128",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(26),
        populations=["youth"]),
    org("Community Solutions", "outpatient",
        "Morgan Hill (see provider directory)", "Morgan Hill", "(408) 555-0129",
        ["outpatient_SUD", "counseling"], 30, fresh_bg(11),
        website="communitysolutions.org"),
    org("SCC Behavioral Health Services — Gateway Call Center", "outpatient",
        "San Jose", "San Jose", "(408) 555-0130",
        ["screening_referral"], 30, fresh_bg(6),
        insurance=["Drug Medi-Cal", "free"], website="bhsd.santaclaracounty.gov"),
    org("Pathway Society, Inc. — Residential", "residential",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0131",
        ["residential", "detox"], 7, fresh_bg(2), website="pathwaysociety.org"),
    org("Parisi House on the Hill", "residential",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0132",
        ["residential"], 7, fresh_bg(5),
        populations=["women", "women_with_children"], website="parisihouse.com"),
    org("Salvation Army Adult Rehabilitation Center", "residential",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0133",
        ["residential"], 7, stale_bg(150), insurance=["free"]),
    org("Mariposa Lodge (Community Solutions)", "residential",
        "Morgan Hill (see provider directory)", "Morgan Hill", "(408) 555-0134",
        ["residential"], 7, stale_bg(140, COUNTY_DIR),
        populations=["women"], website="communitysolutions.org"),
    org("Support Systems Homes — Sober Living", "recovery_residence",
        "San Jose (multiple homes)", "San Jose", "(408) 555-0135",
        ["sober_living", "recovery_housing"], 7, fresh_bg(2),
        insurance=["private", "sliding scale"], website="supportsystemshomes.org"),
    org("HealthRIGHT 360 — Sober Living Environments", "recovery_residence",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0136",
        ["sober_living", "recovery_housing"], 7, stale_bg(130),
        website="healthright360.org"),
    org("Pathway Society — Transitional Housing", "recovery_residence",
        "San Jose (see provider directory)", "San Jose", "(408) 555-0137",
        ["sober_living", "recovery_housing"], 7, stale_bg(160, COUNTY_DIR),
        website="pathwaysociety.org"),
    org("Recovery Café San José", "peer_support",
        "San Jose (downtown)", "San Jose", "(408) 555-0138",
        ["peer_support"], 60, fresh_bg(20), insurance=["free"],
        website="recoverycafesj.org"),
    org("AA Santa Clara County Intergroup", "peer_support",
        "San Jose", "San Jose", "(408) 555-0139",
        ["AA", "peer_support"], 60, stale_bg(30), insurance=["free"]),
    org("Narcotics Anonymous — Santa Clara Area", "peer_support",
        "San Jose", "San Jose", "(408) 555-0140",
        ["NA", "peer_support"], 60, stale_bg(90), insurance=["free"]),
    org("SMART Recovery South Bay", "peer_support",
        "San Jose", "San Jose", "(408) 555-0141",
        ["SMART", "peer_support"], 60, stale_bg(40), insurance=["free"]),
]


def main() -> None:
    data = DEMO_SEVEN + BACKGROUND
    moud = {"methadone", "buprenorphine", "naltrexone"}
    moud_count = sum(1 for o in data if moud & set(o["services"]))
    assert moud_count == 7, f"demo requires exactly 7 MOUD resources, got {moud_count}"
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {len(data)} resources to {OUT}")


if __name__ == "__main__":
    main()
