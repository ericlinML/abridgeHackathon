"""Santa Clara County public Power BI facility-capacity adapter."""

import asyncio
import json
import os
import re
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from playwright.async_api import Page, async_playwright

from src.ingestion.normalization import (
    clean_text,
    normalized_key,
    parse_california_address,
    parse_source_date,
    unique_sorted,
)
from src.ingestion.types import NormalizedResource, ScrapeBatch, SourceClaim, SourceStructureError

SOURCE = "scc_capacity_dashboard"
SOURCE_LABEL = "Santa Clara County facility capacity dashboard"
LANDING_URL = "https://bhdp.santaclaracounty.gov/resources/facility-capacities"
USER_AGENT = "RecoveryNavigator/1.0 (+evidence-preserving public-data import)"
ALIASES_PATH = Path(__file__).resolve().parents[2] / "data" / "resource_aliases.json"

CAPACITY_HEADERS = [
    "Level Of Care",
    "Service Focus",
    "Facility Name",
    "ActiveYN",
    "Geography",
    "Total Available Capacity",
    "Total Contracted Capacity",
    "ScheduleDate",
]
CONTACT_HEADERS = [
    "Level of Care",
    "Service Focus",
    "Facility Name",
    "Facility Addresses",
    "Facility Phone Number",
    "Facility Fax Number",
    "Contact",
]


def _validate_report_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "app.powerbigov.us":
        raise SourceStructureError(f"Unexpected capacity report host: {url}")
    if "/view" not in parsed.path:
        raise SourceStructureError(f"Unexpected capacity report path: {url}")
    return url


def discover_report_url(html: str, base_url: str = LANDING_URL) -> str:
    soup = BeautifulSoup(html, "html.parser")
    frames = [
        urljoin(base_url, str(frame.get("src", "")))
        for frame in soup.find_all("iframe")
        if "powerbigov.us/view" in str(frame.get("src", ""))
    ]
    if len(frames) != 1:
        raise SourceStructureError(f"Expected one public Power BI report, found {len(frames)}")
    return _validate_report_url(frames[0])


def load_aliases(path: Path = ALIASES_PATH) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {"capacity_contact_names": {}, "resource_name_aliases": {}}
    data = json.loads(path.read_text())
    return {
        "capacity_contact_names": dict(data.get("capacity_contact_names", {})),
        "resource_name_aliases": dict(data.get("resource_name_aliases", {})),
    }


def _normalized_aliases(values: dict[str, str]) -> dict[str, str]:
    return {normalized_key(key): clean_text(value) for key, value in values.items()}


def _int_value(value: str) -> int:
    normalized = clean_text(value).replace(",", "")
    if not re.fullmatch(r"-?\d+", normalized):
        raise ValueError(f"Expected integer capacity, got {value!r}")
    return int(normalized)


def _services_for_level(level: str) -> list[str]:
    key = normalized_key(level)
    services: set[str] = set()
    if "recovery residence" in key:
        services.add("recovery_housing")
    if "residential" in key:
        services.add("residential")
    if key == "wm" or "withdrawal management" in key:
        services.add("withdrawal_management")
    if "opioid treatment" in key:
        services.add("opioid_treatment_program")
    if "outpatient" in key:
        services.add("outpatient_SUD")
    return unique_sorted(services)


def _category_for(services: list[str]) -> str:
    if "opioid_treatment_program" in services:
        return "OTP"
    if "recovery_housing" in services:
        return "recovery_residence"
    if "residential" in services or "withdrawal_management" in services:
        return "residential"
    return "outpatient"


def _row_value(row: dict[str, str], *names: str) -> str:
    normalized = {normalized_key(key): clean_text(value) for key, value in row.items()}
    for name in names:
        value = normalized.get(normalized_key(name), "")
        if value:
            return value
    return ""


def build_capacity_batch(
    capacity_rows: list[dict[str, str]],
    contact_rows: list[dict[str, str]],
    source_url: str,
    aliases: dict[str, dict[str, str]] | None = None,
    fetched_at: datetime | None = None,
) -> ScrapeBatch:
    aliases = aliases or {"capacity_contact_names": {}, "resource_name_aliases": {}}
    fetched_at = fetched_at or datetime.now()
    contact_aliases = _normalized_aliases(aliases.get("capacity_contact_names", {}))
    resource_aliases = _normalized_aliases(aliases.get("resource_name_aliases", {}))

    contacts: dict[tuple[str, str], dict[str, str]] = {}
    contacts_by_name: dict[str, list[dict[str, str]]] = {}
    for row in contact_rows:
        if normalized_key(_row_value(row, "Service Focus")) != "suts":
            continue
        name = _row_value(row, "Facility Name")
        if name:
            name_key = normalized_key(name)
            level_key = normalized_key(_row_value(row, "Level Of Care", "Level of Care"))
            contacts[(name_key, level_key)] = row
            contacts_by_name.setdefault(name_key, []).append(row)

    resources: list[NormalizedResource] = []
    warnings: list[str] = []
    quarantined = 0
    source_dates: list[datetime] = []
    checksum_rows: list[dict[str, str]] = []

    for row in capacity_rows:
        if normalized_key(_row_value(row, "Service Focus")) != "suts":
            continue
        source_name = _row_value(row, "Facility Name")
        level = _row_value(row, "Level Of Care", "Level of Care")
        geography = _row_value(row, "Geography")
        active_value = _row_value(row, "ActiveYN", "Active YN") or "Y"
        schedule_value = _row_value(row, "ScheduleDate", "Schedule Date")
        if not source_name or not level or not schedule_value:
            quarantined += 1
            warnings.append("Capacity row quarantined: missing facility, level, or date")
            continue
        try:
            available = _int_value(_row_value(row, "Total Available Capacity"))
            contracted = _int_value(_row_value(row, "Total Contracted Capacity"))
            observed_at = parse_source_date(schedule_value)
        except ValueError as exc:
            quarantined += 1
            warnings.append(f"{source_name}: {exc}")
            continue

        source_dates.append(observed_at)
        source_key = normalized_key(source_name)
        contact_name = contact_aliases.get(source_key, source_name)
        contact_key = normalized_key(contact_name)
        contact = contacts.get((contact_key, normalized_key(level)), {})
        if not contact and len(contacts_by_name.get(contact_key, [])) == 1:
            contact = contacts_by_name[contact_key][0]
        checksum_rows.append({"capacity": row, "contact": contact})
        address_value = _row_value(contact, "Facility Addresses", "Facility Address")
        phone = _row_value(contact, "Facility Phone Number", "Phone")
        canonical_alias = resource_aliases.get(source_key)
        allow_name_only = bool(canonical_alias)
        resource_name = canonical_alias or source_name
        if not address_value and not phone and not allow_name_only:
            quarantined += 1
            warnings.append(
                f"{source_name}: no contact match; add an explicit alias before import"
            )
            continue

        address, city, state, postal_code = parse_california_address(address_value)
        services = _services_for_level(level)
        category = _category_for(services)
        external_key = "|".join(
            [normalized_key(source_name), normalized_key(level), normalized_key(geography)]
        )
        external_id = f"scc-capacity-{sha256(external_key.encode()).hexdigest()[:24]}"
        common_claim = {
            "observed_at": observed_at,
            "method": "capacity_dashboard_import",
            "source": SOURCE_LABEL,
            "source_url": source_url,
            "source_record_id": external_id,
            "confidence": "medium",
        }
        claims = [
            SourceClaim(field="available_capacity", value=str(available), **common_claim),
            SourceClaim(field="contracted_capacity", value=str(contracted), **common_claim),
            SourceClaim(
                field="capacity_as_of", value=observed_at.date().isoformat(), **common_claim
            ),
            SourceClaim(field="level_of_care", value=level, **common_claim),
            SourceClaim(field="service_focus", value="SUTS", **common_claim),
            SourceClaim(field="geography", value=geography or "unknown", **common_claim),
            SourceClaim(field="capacity_listing_active", value=active_value, **common_claim),
            SourceClaim(field="source_facility_name", value=source_name, **common_claim),
        ]
        if available > contracted:
            warnings.append(
                f"{source_name}: available capacity {available} exceeds contracted {contracted}"
            )
        source_active = normalized_key(active_value) in {"y", "yes", "true", "active"}
        resources.append(
            NormalizedResource(
                external_id=external_id,
                name=resource_name,
                category=category,
                address=address,
                city=city,
                state=state,
                postal_code=postal_code,
                phone=phone,
                services=services,
                modalities=[level],
                cadence_days=7 if category in {"OTP", "residential", "recovery_residence"} else 30,
                source_active=source_active,
                allow_name_only_match=allow_name_only,
                claims=claims,
            )
        )

    if not resources:
        raise SourceStructureError("Capacity report contained no importable SUTS resources")
    latest_source_date = max(source_dates, default=None)
    if latest_source_date and fetched_at - latest_source_date > timedelta(days=7):
        warnings.append(
            "Capacity source date is more than seven days older than the fetch date"
        )
    checksum_payload = json.dumps(checksum_rows, sort_keys=True, separators=(",", ":"))
    return ScrapeBatch(
        source=SOURCE,
        source_url=source_url,
        checksum=sha256(checksum_payload.encode()).hexdigest(),
        resources=sorted(resources, key=lambda item: item.name.casefold()),
        source_published_at=latest_source_date,
        warnings=warnings,
        quarantined_count=quarantined,
    )


def _validate_headers(headers: list[str], expected_headers: list[str]) -> None:
    normalized_headers = {normalized_key(value) for value in headers}
    missing = [
        value
        for value in expected_headers
        if normalized_key(value) not in normalized_headers
    ]
    if missing:
        raise SourceStructureError(f"Power BI grid is missing columns: {', '.join(missing)}")


def parse_grid_snapshot_html(
    html: str, expected_headers: list[str]
) -> list[dict[str, str]]:
    """Parse one saved/visible accessibility-grid snapshot for offline tests."""
    soup = BeautifulSoup(html, "html.parser")
    grids = soup.select('[role="grid"]')
    if len(grids) != 1:
        raise SourceStructureError(f"Expected one Power BI data grid, found {len(grids)}")
    grid = grids[0]
    headers = [
        clean_text(node.get_text(" "))
        for node in grid.select('[role="columnheader"]')
    ]
    _validate_headers(headers, expected_headers)
    rows_by_key: dict[str, dict[str, str]] = {}
    for row_node in grid.select('[role="row"]'):
        cells = [
            clean_text(node.get_text(" "))
            for node in row_node.select('[role="gridcell"]')
        ]
        if len(cells) < len(headers):
            continue
        row = {headers[index]: cells[index] for index in range(len(headers))}
        rows_by_key[json.dumps(row, sort_keys=True)] = row
    if not rows_by_key:
        raise SourceStructureError("Power BI grid contained no data rows")
    return list(rows_by_key.values())


async def _extract_virtual_grid(
    page: Page, expected_headers: list[str], maximum_scrolls: int = 500
) -> list[dict[str, str]]:
    grid = page.get_by_role("grid")
    await grid.wait_for(state="visible", timeout=60_000)
    if await grid.count() != 1:
        raise SourceStructureError("Expected exactly one Power BI data grid")
    headers = [
        clean_text(value)
        for value in await grid.get_by_role("columnheader").all_inner_texts()
    ]
    _validate_headers(headers, expected_headers)

    rows_by_key: dict[str, dict[str, str]] = {}
    stale_scrolls = 0
    previous_count = -1
    for _ in range(maximum_scrolls):
        rows = grid.get_by_role("row")
        for index in range(await rows.count()):
            cells = await rows.nth(index).get_by_role("gridcell").all_inner_texts()
            if len(cells) < len(headers):
                continue
            row = {
                headers[cell_index]: clean_text(cells[cell_index])
                for cell_index in range(len(headers))
            }
            key = json.dumps(row, sort_keys=True)
            rows_by_key[key] = row
        current_count = len(rows_by_key)
        stale_scrolls = stale_scrolls + 1 if current_count == previous_count else 0
        previous_count = current_count
        if stale_scrolls >= 4:
            break
        down = page.get_by_role("button", name="Scroll down")
        if await down.count() != 1 or not await down.is_enabled():
            break
        await down.click()
        await page.wait_for_timeout(75)
    if not rows_by_key:
        raise SourceStructureError("Power BI grid contained no data rows")
    return list(rows_by_key.values())


async def _scrape_report(report_url: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(headless=True)
        except Exception as exc:
            raise RuntimeError(
                "Chromium is unavailable; run `uv run playwright install chromium`"
            ) from exc
        try:
            page = await browser.new_page(user_agent=USER_AGENT)
            await page.goto(report_url, wait_until="domcontentloaded", timeout=60_000)
            capacity_rows = await _extract_virtual_grid(page, CAPACITY_HEADERS)
            next_page = page.get_by_role("button", name="Next Page")
            if await next_page.count() != 1:
                raise SourceStructureError("Power BI report is missing its Next Page button")
            await next_page.click()
            await page.wait_for_timeout(750)
            contact_rows = await _extract_virtual_grid(page, CONTACT_HEADERS)
            return capacity_rows, contact_rows
        finally:
            await browser.close()


def scrape_capacity(client: httpx.Client | None = None) -> ScrapeBatch:
    owns_client = client is None
    client = client or httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(45),
        headers={"User-Agent": USER_AGENT},
    )
    discovery_warnings: list[str] = []
    try:
        response = client.get(LANDING_URL)
        if response.status_code == 403:
            configured_url = os.environ.get("SCC_CAPACITY_REPORT_URL", "")
            if not configured_url:
                raise SourceStructureError(
                    "County capacity landing page blocked automated access; set "
                    "SCC_CAPACITY_REPORT_URL to its current public Power BI iframe URL"
                )
            report_url = _validate_report_url(configured_url)
            discovery_warnings.append(
                "County landing page blocked automated access; used the configured "
                "public Power BI iframe URL"
            )
        else:
            response.raise_for_status()
            report_url = discover_report_url(response.text, str(response.url))
    finally:
        if owns_client:
            client.close()
    capacity_rows, contact_rows = asyncio.run(_scrape_report(report_url))
    batch = build_capacity_batch(capacity_rows, contact_rows, report_url, load_aliases())
    batch.warnings[0:0] = discovery_warnings
    return batch
