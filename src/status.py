"""Freshness, conflict, due-queue, and search logic.

Everything is derived from the append-only VerificationEvent log — a field's
current value is simply its most recent answered event. All functions are pure
(no DB access) so they can be unit-tested directly.
"""

from datetime import datetime, timedelta

from src.models import Resource, VerificationEvent

TRACKED_FIELDS = ["accepting_new_patients", "intake_hours", "va_community_care"]
SOURCE_IMPORT_METHODS = {"directory_import", "capacity_dashboard_import"}

FRESH = "fresh"
OVERDUE = "overdue"
CONFLICTING = "conflicting"
UNKNOWN = "unknown"

STATE_LABELS = {
    FRESH: "✓ fresh",
    OVERDUE: "? overdue",
    CONFLICTING: "⚠ conflicting",
    UNKNOWN: "? unknown",
}


def events_for_field(
    events: list[VerificationEvent], field: str
) -> list[VerificationEvent]:
    return sorted(
        (e for e in events if e.field == field),
        key=lambda e: e.observed_at,
        reverse=True,
    )


def current_value(events: list[VerificationEvent], field: str) -> str | None:
    """Latest answered value for a field, or None if never verified."""
    for e in events_for_field(events, field):
        if e.outcome == "answered":
            return e.value
    return None


def latest_claim_groups(
    events: list[VerificationEvent], method: str
) -> list[dict[str, VerificationEvent]]:
    """Latest coherent field set for each external source record."""
    groups: dict[str, dict[str, VerificationEvent]] = {}
    imported = sorted(events, key=lambda event: event.observed_at, reverse=True)
    for event in imported:
        if event.method != method or event.outcome != "answered":
            continue
        record_id = event.source_record_id or f"legacy-{event.resource_id}"
        groups.setdefault(record_id, {}).setdefault(event.field, event)
    return sorted(
        groups.values(),
        key=lambda group: max(event.observed_at for event in group.values()),
        reverse=True,
    )


def field_conflict(events: list[VerificationEvent], field: str) -> bool:
    """True when the two most recent answered events for a field disagree
    across different sources — unless the newest is a high-confidence direct
    verification, which supersedes older sources and settles the question."""
    answered = [e for e in events_for_field(events, field) if e.outcome == "answered"]
    if len(answered) < 2:
        return False
    a, b = answered[0], answered[1]
    if a.confidence == "high" and a.method not in SOURCE_IMPORT_METHODS:
        return False
    return a.value != b.value and a.source != b.source


def last_verified(events: list[VerificationEvent]) -> datetime | None:
    """Most recent answered event across tracked fields."""
    dates = [
        e.observed_at
        for e in events
        if (
            e.outcome == "answered"
            and e.field in TRACKED_FIELDS
            and e.method not in SOURCE_IMPORT_METHODS
        )
    ]
    return max(dates) if dates else None


def last_attempt(events: list[VerificationEvent]) -> datetime | None:
    dates = [e.observed_at for e in events]
    return max(dates) if dates else None


def next_due(
    resource: Resource, events: list[VerificationEvent], today: datetime | None = None
) -> datetime:
    today = today or datetime.now()
    verified = last_verified(events)
    if verified is None:
        return today  # never verified → due immediately
    return verified + timedelta(days=resource.cadence_days)


def resource_state(
    resource: Resource, events: list[VerificationEvent], today: datetime | None = None
) -> str:
    today = today or datetime.now()
    if any(field_conflict(events, f) for f in TRACKED_FIELDS):
        return CONFLICTING
    verified = last_verified(events)
    if verified is None:
        return UNKNOWN
    if verified + timedelta(days=resource.cadence_days) < today:
        return OVERDUE
    return FRESH


def is_due(
    resource: Resource, events: list[VerificationEvent], today: datetime | None = None
) -> bool:
    today = today or datetime.now()
    return resource.priority_flag or resource_state(resource, events, today) in (
        OVERDUE,
        CONFLICTING,
        UNKNOWN,
    )


def due_queue(
    pairs: list[tuple[Resource, list[VerificationEvent]]],
    today: datetime | None = None,
) -> list[tuple[Resource, list[VerificationEvent]]]:
    """Order (resource, events) pairs for the next verification cycle:
    prioritized resources first, then most-overdue first."""
    today = today or datetime.now()
    due = [(r, ev) for r, ev in pairs if is_due(r, ev, today)]

    def sort_key(pair: tuple[Resource, list[VerificationEvent]]):
        r, ev = pair
        overdue_by = (today - next_due(r, ev, today)).days
        return (not r.priority_flag, -overdue_by)

    return sorted(due, key=sort_key)


# --- search -----------------------------------------------------------------

SERVICE_EXPANSIONS: dict[str, set[str]] = {
    "MOUD": {"methadone", "buprenorphine", "naltrexone", "opioid_treatment_program"},
    "OTP": {"methadone", "opioid_treatment_program"},
    "residential": {"residential"},
    "detox": {"detox", "withdrawal_management"},
    "outpatient_SUD": {"outpatient_SUD", "counseling", "IOP"},
    "recovery_housing": {"recovery_housing", "sober_living"},
    "peer_support": {"peer_support", "AA", "NA", "SMART"},
}


def matches_search(
    resource: Resource,
    service_category: str | None = None,
    city: str | None = None,
    insurance: str | None = None,
) -> bool:
    if not resource.is_active:
        return False
    if service_category and service_category != "all":
        wanted = SERVICE_EXPANSIONS.get(service_category, {service_category})
        if not wanted & set(resource.services):
            return False
    if city and resource.city.lower() != city.lower():
        return False
    if insurance and insurance not in resource.insurance:
        return False
    return True
