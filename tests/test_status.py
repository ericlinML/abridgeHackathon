"""Unit tests for the pure freshness/conflict/due-queue/search logic."""

from datetime import datetime, timedelta

from src import status
from src.models import Resource, VerificationEvent

NOW = datetime(2026, 7, 18, 12, 0)


def ev(
    field,
    value,
    days_ago,
    method="phone",
    source="phone",
    confidence="high",
    outcome="answered",
):
    observed_at = NOW - timedelta(days=days_ago)
    return VerificationEvent(
        resource_id=1,
        field=field,
        value=value,
        method=method,
        outcome=outcome,
        source=source,
        confidence=confidence,
        observed_at=observed_at,
        created_at=observed_at,
    )


def res(cadence_days=7, priority=False, services=None):
    return Resource(
        id=1,
        name="Test Clinic",
        category="OTP",
        address="x",
        city="San Jose",
        phone="4080000000",
        services=services or ["methadone"],
        cadence_days=cadence_days,
        priority_flag=priority,
    )


def test_current_value_prefers_latest_answered():
    events = [
        ev("accepting_new_patients", "false", 30),
        ev("accepting_new_patients", "true", 3),
        ev("contact_attempt", "no answer", 1, outcome="no_answer"),
    ]
    assert status.current_value(events, "accepting_new_patients") == "true"


def test_fresh_within_cadence():
    assert (
        status.resource_state(res(7), [ev("accepting_new_patients", "true", 3)], NOW)
        == status.FRESH
    )


def test_overdue_past_cadence():
    assert (
        status.resource_state(res(7), [ev("accepting_new_patients", "true", 10)], NOW)
        == status.OVERDUE
    )


def test_unknown_without_events():
    assert status.resource_state(res(7), [], NOW) == status.UNKNOWN


def test_conflict_when_recent_sources_disagree():
    events = [
        ev("intake_hours", "Mon-Fri 8-11", 90, method="directory_import",
           source="county directory", confidence="low"),
        ev(
            "intake_hours",
            "Tue/Thu 1-3",
            11,
            method="email",
            source="email",
            confidence="medium",
        ),
    ]
    assert status.field_conflict(events, "intake_hours")
    assert status.resource_state(res(7), events, NOW) == status.CONFLICTING


def test_high_confidence_direct_verification_resolves_conflict():
    events = [
        ev("intake_hours", "Mon-Fri 8-11", 90, method="directory_import",
           source="county directory", confidence="low"),
        ev(
            "intake_hours",
            "Tue/Thu 1-3",
            11,
            method="email",
            source="email",
            confidence="medium",
        ),
        ev(
            "intake_hours",
            "Mon/Wed/Fri 7-9",
            0,
            method="phone",
            source="phone",
            confidence="high",
        ),
    ]
    assert not status.field_conflict(events, "intake_hours")
    assert status.resource_state(res(7), events, NOW) == status.FRESH


def test_no_answer_does_not_refresh():
    events = [
        ev("accepting_new_patients", "true", 20),
        ev("contact_attempt", "no answer", 1, outcome="no_answer"),
    ]
    assert status.resource_state(res(7), events, NOW) == status.OVERDUE


def test_due_queue_priority_first_then_most_overdue():
    fresh = (res(7), [ev("accepting_new_patients", "true", 1)])
    fresh[0].id, fresh[0].name = 1, "Fresh"
    very_overdue = (res(7), [ev("accepting_new_patients", "true", 100)])
    very_overdue[0].id, very_overdue[0].name = 2, "VeryOverdue"
    slightly_overdue_priority = (
        res(7, priority=True), [ev("accepting_new_patients", "true", 9)]
    )
    slightly_overdue_priority[0].id = 3
    slightly_overdue_priority[0].name = "Priority"

    queue = status.due_queue(
        [fresh, very_overdue, slightly_overdue_priority], NOW
    )
    names = [r.name for r, _ in queue]
    assert names == ["Priority", "VeryOverdue"]  # fresh not due; priority jumps


def test_priority_flag_makes_fresh_resource_due():
    fresh_priority = (res(7, priority=True), [ev("accepting_new_patients", "true", 1)])
    assert status.is_due(*fresh_priority, NOW)


def test_moud_search_expansion():
    otp = res(services=["methadone", "counseling"])
    counseling_only = res(services=["counseling", "outpatient_SUD"])
    assert status.matches_search(otp, "MOUD")
    assert not status.matches_search(counseling_only, "MOUD")
    assert status.matches_search(counseling_only, "outpatient_SUD")


def test_search_city_and_insurance_filters():
    r = res()
    r.insurance = ["VA Community Care"]
    assert status.matches_search(r, "all", city="san jose")
    assert not status.matches_search(r, "all", city="Gilroy")
    assert status.matches_search(r, "all", insurance="VA Community Care")
    assert not status.matches_search(r, "all", insurance="private")


def test_imported_panel_and_capacity_claims_do_not_refresh_general_status():
    events = [
        ev(
            "medi_cal_panel_status",
            "accepting",
            1,
            method="directory_import",
            source="county directory",
            confidence="medium",
        ),
        ev(
            "available_capacity",
            "4",
            0,
            method="capacity_dashboard_import",
            source="county dashboard",
            confidence="medium",
        ),
    ]

    assert status.current_value(events, "accepting_new_patients") is None
    assert status.last_verified(events) is None
    assert status.resource_state(res(7), events, NOW) == status.UNKNOWN


def test_inactive_resources_are_hidden_from_search():
    resource = res()
    resource.is_active = False

    assert not status.matches_search(resource, "all")
