from datetime import datetime
from pathlib import Path

import pytest

from src.ingestion.capacity import (
    CAPACITY_HEADERS,
    CONTACT_HEADERS,
    build_capacity_batch,
    discover_report_url,
    parse_grid_snapshot_html,
    scrape_capacity,
)
from src.ingestion.types import SourceStructureError

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture_rows():
    capacity = parse_grid_snapshot_html(
        (FIXTURES / "capacity_page_1.html").read_text(), CAPACITY_HEADERS
    )
    contacts = parse_grid_snapshot_html(
        (FIXTURES / "capacity_page_2.html").read_text(), CONTACT_HEADERS
    )
    return capacity, contacts


def test_capacity_dom_fixtures_join_filter_deduplicate_and_flag_anomalies():
    capacity, contacts = _fixture_rows()

    batch = build_capacity_batch(
        capacity,
        contacts,
        "https://app.powerbigov.us/view?r=fixture",
        fetched_at=datetime(2026, 7, 19),
    )

    assert len(capacity) == 2  # one duplicate virtual row was removed
    assert len(batch.resources) == 1  # the MHS row is out of scope
    resource = batch.resources[0]
    assert resource.name == "Serenity Recovery"
    assert resource.city == "San Jose"
    assert resource.phone == "(408) 200-1000"
    claims = {claim.field: claim.value for claim in resource.claims}
    assert claims["available_capacity"] == "12"
    assert claims["contracted_capacity"] == "10"
    assert claims["service_focus"] == "SUTS"
    assert claims["capacity_as_of"] == "2026-06-01"
    assert "accepting_new_patients" not in claims
    assert any("exceeds contracted" in warning for warning in batch.warnings)
    assert any("seven days" in warning for warning in batch.warnings)


def test_capacity_dom_fixture_fails_closed_when_column_is_renamed():
    malformed = (FIXTURES / "capacity_page_1.html").read_text().replace(
        "ScheduleDate", "UpdatedDate"
    )

    with pytest.raises(SourceStructureError, match="ScheduleDate"):
        parse_grid_snapshot_html(malformed, CAPACITY_HEADERS)


def test_capacity_rows_without_contact_are_quarantined():
    capacity, contacts = _fixture_rows()
    capacity.append(
        {
            "Level Of Care": "Residential",
            "Service Focus": "SUTS",
            "Facility Name": "Unmatched Facility",
            "ActiveYN": "Y",
            "Geography": "South",
            "Total Available Capacity": "1",
            "Total Contracted Capacity": "2",
            "ScheduleDate": "2026-07-18",
        }
    )

    batch = build_capacity_batch(
        capacity,
        contacts,
        "https://app.powerbigov.us/view?r=fixture",
        fetched_at=datetime(2026, 7, 19),
    )

    assert batch.quarantined_count == 1
    assert len(batch.resources) == 1
    assert any("no contact match" in warning for warning in batch.warnings)


def test_capacity_missing_structural_values_fails_closed():
    capacity, contacts = _fixture_rows()
    broken = [{key: value for key, value in capacity[0].items() if key != "ScheduleDate"}]

    with pytest.raises(SourceStructureError, match="no importable"):
        build_capacity_batch(
            broken,
            contacts,
            "https://app.powerbigov.us/view?r=fixture",
        )


def test_capacity_landing_discovers_and_validates_public_iframe():
    html = """
    <iframe src="https://app.powerbigov.us/view?r=public-fixture"></iframe>
    """

    assert discover_report_url(html) == (
        "https://app.powerbigov.us/view?r=public-fixture"
    )


def test_capacity_cloudflare_failure_has_actionable_fail_closed_error(monkeypatch):
    class ForbiddenResponse:
        status_code = 403

    class FakeClient:
        def get(self, url):
            return ForbiddenResponse()

    monkeypatch.delenv("SCC_CAPACITY_REPORT_URL", raising=False)

    with pytest.raises(SourceStructureError, match="SCC_CAPACITY_REPORT_URL"):
        scrape_capacity(FakeClient())
