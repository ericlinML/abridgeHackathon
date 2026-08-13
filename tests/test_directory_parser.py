from pathlib import Path

import pytest

from src.ingestion.directory import (
    discover_pdf_url,
    parse_directory_pages,
)
from src.ingestion.types import SourceStructureError

FIXTURES = Path(__file__).parent / "fixtures"


def test_directory_parser_aggregates_people_to_facility_locations():
    pages = (FIXTURES / "directory_pages.txt").read_text().split("\f")

    batch = parse_directory_pages(
        pages,
        "https://files.santaclaracounty.gov/sud-directory.pdf",
        checksum="fixture-checksum",
    )

    assert batch.checksum == "fixture-checksum"
    assert batch.source_published_at.date().isoformat() == "2026-06-15"
    assert len(batch.resources) == 2
    san_jose = next(resource for resource in batch.resources if resource.city == "San Jose")
    gilroy = next(resource for resource in batch.resources if resource.city == "Gilroy")
    assert san_jose.phone == "(408) 200-1000"
    assert san_jose.website == "https://serenity.example.org"
    assert san_jose.languages == ["English", "Spanish", "Vietnamese"]
    assert san_jose.modalities == ["Intensive Outpatient", "Outpatient"]
    assert san_jose.populations == ["Adults", "Veterans", "Young adults"]
    assert san_jose.claims[0].field == "medi_cal_panel_status"
    assert san_jose.claims[0].value == "mixed"
    assert san_jose.claims[0].observed_at.date().isoformat() == "2026-05-31"
    assert gilroy.claims[0].value == "unknown"
    assert gilroy.website == ""
    assert all("fixture-only" not in resource.payload_hash() for resource in batch.resources)


def test_directory_parser_fails_closed_on_malformed_provider_page():
    pages = [
        "Data Updated 05/31/2026\nDirectory Updated 06/15/2026",
        "Service Type: Substance Use Treatment\nPanel Status: Accepting",
    ]

    with pytest.raises(SourceStructureError, match="facility header"):
        parse_directory_pages(pages, "https://files.santaclaracounty.gov/test.pdf")


def test_directory_parser_supports_current_bottom_location_layout():
    pages = [
        "Data Updated 07/13/2026\nDirectory Updated 07/13/2026",
        """Practitioner identity must not be retained
Service Type Substance Abuse Treatment Service
Gender Undisclosed
Specialty Counseling
CA license # fixture-only
Language English,Spanish
National Provider Identification fixture-only
Population Served & Cultural Capabilities Adults, Older Adults
Modality Opioid Treatment Program
Cultural Competency Training Yes
Panel Status Accepting New Medi-Cal Members
Telehealth In-person and telehealth
Accepting New Children's Health Insurance Program (CHIP) members? Only serves adults
Physical Disability Accommodations Wheel Chair accessible
Pathway Society Inc
16433 Monterey Street Suite 140, Morgan Hill, CA 95037
408-782-6300 [Office]
408-782-6363 [Fax]
5""",
    ]

    batch = parse_directory_pages(pages, "https://files.santaclaracounty.gov/test.pdf")

    assert len(batch.resources) == 1
    resource = batch.resources[0]
    assert resource.name == "Pathway Society Inc"
    assert resource.city == "Morgan Hill"
    assert resource.phone == "408-782-6300"
    assert resource.category == "OTP"
    assert "Practitioner identity" not in resource.payload_hash()


def test_directory_discovery_uses_english_sud_link_not_versioned_url():
    html = """
    <p>MENTAL HEALTH</p><h2>Provider Directory</h2>
    <h5>Download [regular font size]</h5>
    <a href="https://files.santaclaracounty.gov/mental-health.pdf">English</a>
    <p>SUBSTANCE USE TREATMENT</p><h2>Provider Directory</h2>
    <h5>Download [regular font size]</h5>
    <a href="https://saevhpservices.blob.core.windows.net/vhp-product-pdfs/current-sud.pdf">
      English
    </a>
    <a href="https://files.santaclaracounty.gov/current-sud-es.pdf">Spanish</a>
    <h5>Download [large font size]</h5>
    <a href="https://files.santaclaracounty.gov/current-sud-large.pdf">English</a>
    """

    assert discover_pdf_url(html) == (
        "https://saevhpservices.blob.core.windows.net/vhp-product-pdfs/current-sud.pdf"
    )
