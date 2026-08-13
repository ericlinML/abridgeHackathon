"""Santa Clara County SUD provider-directory PDF adapter."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from urllib.parse import urljoin, urlparse

import httpx
import pdfplumber
from bs4 import BeautifulSoup

from src.ingestion.normalization import (
    clean_text,
    normalized_key,
    parse_california_address,
    parse_source_date,
    unique_sorted,
)
from src.ingestion.types import NormalizedResource, ScrapeBatch, SourceClaim, SourceStructureError

SOURCE = "scc_sud_directory"
SOURCE_LABEL = "Santa Clara County SUD provider directory"
LANDING_URL = (
    "https://bhsd.santaclaracounty.gov/member-support/"
    "how-can-i-get-provider-list"
)
USER_AGENT = "RecoveryNavigator/1.0 (+evidence-preserving public-data import)"
PDF_HOSTS = {
    "files.santaclaracounty.gov",
    "saevhpservices.blob.core.windows.net",
}
# The County currently links this unversioned product endpoint. It is used only
# when Cloudflare blocks automated access to the landing page; normal operation
# still discovers and follows the page link.
CANONICAL_PDF_FALLBACK_URL = (
    "https://saevhpservices.blob.core.windows.net/vhp-product-pdfs/"
    "bhd.suts.provider.directory.en-US.pdf"
)

_LABELS = [
    "Service Type",
    "Gender",
    "Specialty",
    "CA license #",
    "Language",
    "National Provider Identification",
    "National Provider Identification (NPI)",
    "Web Site",
    "Population Served & Cultural Capabilities",
    "Modality",
    "Cultural Competency Training",
    "Panel Status",
    "Telehealth",
    "Accepting New Children's Health Insurance Program (CHIP) members?",
    "Physical Disability Accommodations",
    "Address",
]
_PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}")
_HEADER_RE = re.compile(r"^(?P<name>.+?)\s+:\s+(?P<address>.+(?:CA|C A)\s+\d{5}(?:-\d{4})?)$", re.I)
_ADDRESS_END_RE = re.compile(r"(?:CA|C\s*A)\s+\d{5}(?:-\d{4})?\s*$", re.I)


@dataclass
class _DirectoryEntry:
    name: str
    address: str
    city: str
    state: str
    postal_code: str
    phone: str
    website: str
    modalities: list[str]
    populations: list[str]
    languages: list[str]
    telehealth: list[str]
    accessibility: list[str]
    panel_status: str


@dataclass
class _FacilityAggregate:
    name: str
    address: str
    city: str
    state: str
    postal_code: str
    phones: set[str] = field(default_factory=set)
    websites: set[str] = field(default_factory=set)
    modalities: set[str] = field(default_factory=set)
    populations: set[str] = field(default_factory=set)
    languages: set[str] = field(default_factory=set)
    telehealth: set[str] = field(default_factory=set)
    accessibility: set[str] = field(default_factory=set)
    panel_statuses: set[str] = field(default_factory=set)


def discover_pdf_url(html: str, base_url: str = LANDING_URL) -> str:
    soup = BeautifulSoup(html, "html.parser")
    candidates = []
    for link in soup.find_all("a", href=True):
        href = str(link["href"])
        if ".pdf" not in href.lower() or clean_text(link.get_text()).lower() != "english":
            continue
        history = [
            clean_text(str(value))
            for value in link.find_all_previous(string=True, limit=80)
            if clean_text(str(value))
        ]
        suts_position = next(
            (
                index
                for index, value in enumerate(history)
                if "substance use treatment" in value.lower()
            ),
            None,
        )
        mental_position = next(
            (
                index
                for index, value in enumerate(history)
                if value.strip().lower() == "mental health"
            ),
            None,
        )
        size_marker = next(
            (value.lower() for value in history if "font size" in value.lower()),
            "",
        )
        is_suts_section = suts_position is not None and (
            mental_position is None or suts_position < mental_position
        )
        is_regular_size = "large font size" not in size_marker
        if is_suts_section and is_regular_size:
            candidates.append(urljoin(base_url, href))
    if len(candidates) != 1:
        raise SourceStructureError(
            f"Expected one English SUD directory PDF link, found {len(candidates)}"
        )
    parsed = urlparse(candidates[0])
    if parsed.scheme != "https" or parsed.hostname not in PDF_HOSTS:
        raise SourceStructureError(f"Unexpected directory PDF host: {candidates[0]}")
    return candidates[0]


def _field_value(text: str, label: str, *, preserve_lines: bool = False) -> str:
    label_pattern = re.escape(label)
    other_labels = "|".join(re.escape(item) for item in _LABELS if item != label)
    match = re.search(
        rf"(?:^|\n){label_pattern}[ \t]*:?[ \t]*(.*?)"
        rf"(?=\n(?:{other_labels})(?:[ \t]*:)?(?:[ \t]+|\n|\Z)|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return ""
    value = match.group(1).strip()
    return value if preserve_lines else clean_text(value)


def _split_values(value: str) -> list[str]:
    return unique_sorted([item for item in re.split(r"\s*,\s*|\s*;\s*", value) if item])


def _panel_status(value: str) -> str:
    normalized = normalized_key(value)
    if "not accepting new medi cal" in normalized:
        return "not_accepting"
    if "accepting new medi cal" in normalized:
        return "accepting"
    return "unknown"


def _website(value: str) -> str:
    value = clean_text(value)
    if normalized_key(value) in {"n a", "na", "none"}:
        return ""
    if value and not re.match(r"https?://", value, re.I):
        return f"https://{value}"
    return value


def _facility_location(
    lines: list[str], address_value: str
) -> tuple[str, str, int | None]:
    for line in lines[:12]:
        match = _HEADER_RE.match(clean_text(line))
        if match:
            return (
                clean_text(match.group("name")),
                clean_text(match.group("address")),
                None,
            )

    address_lines = [clean_text(line) for line in address_value.splitlines() if clean_text(line)]
    for index, line in enumerate(address_lines):
        if re.search(r"(?:CA|C A)\s+\d{5}", line, re.I) and index:
            return address_lines[index - 1], line, None

    for address_end in range(len(lines) - 1, 0, -1):
        if not _ADDRESS_END_RE.search(lines[address_end]):
            continue
        address_start = address_end
        while address_start > 0 and not re.match(
            r"^(?:\d+\b|P\.?\s*O\.?\s+Box\b)", lines[address_start], re.I
        ):
            address_start -= 1
        facility_index = address_start - 1
        if facility_index < 0:
            continue
        facility = clean_text(lines[facility_index])
        address = clean_text(" ".join(lines[address_start : address_end + 1]))
        if facility and address:
            return facility, address, facility_index
    return "", "", None


def _parse_page(text: str) -> _DirectoryEntry | None:
    if not re.search(r"(?:^|\n)Service Type\s*:?[ \t]", text, re.I):
        return None
    lines = [
        clean_text(line)
        for line in text.splitlines()
        if clean_text(line) and "Effective date" not in line
    ]
    address_value = _field_value(text, "Address", preserve_lines=True)
    name, address, facility_index = _facility_location(lines, address_value)
    if not name or not address:
        raise SourceStructureError("Provider page is missing a facility header/address")
    full_address, city, state, postal_code = parse_california_address(address)

    office_match = re.search(rf"({_PHONE_RE.pattern})\s*\[Office\]", text, re.I)
    phone = clean_text(office_match.group(1)) if office_match else ""
    fields_text = "\n".join(lines[:facility_index]) if facility_index else text
    website = _website(_field_value(fields_text, "Web Site"))

    return _DirectoryEntry(
        name=name,
        address=full_address,
        city=city,
        state=state,
        postal_code=postal_code,
        phone=phone,
        website=website,
        modalities=_split_values(_field_value(fields_text, "Modality")),
        populations=_split_values(
            _field_value(fields_text, "Population Served & Cultural Capabilities")
        ),
        languages=_split_values(_field_value(fields_text, "Language")),
        telehealth=_split_values(_field_value(fields_text, "Telehealth")),
        accessibility=_split_values(
            _field_value(fields_text, "Physical Disability Accommodations")
        ),
        panel_status=_panel_status(_field_value(fields_text, "Panel Status")),
    )


def _services_for_modalities(modalities: set[str]) -> list[str]:
    services: set[str] = set()
    for modality in modalities:
        key = normalized_key(modality)
        if "opioid treatment program" in key:
            services.add("opioid_treatment_program")
        if "intensive outpatient" in key:
            services.update({"IOP", "outpatient_SUD"})
        elif "outpatient" in key:
            services.add("outpatient_SUD")
        if "residential" in key:
            services.add("residential")
        if "recovery residence" in key or "sober living" in key:
            services.add("recovery_housing")
        if "withdrawal management" in key or "detox" in key:
            services.add("withdrawal_management")
    return unique_sorted(services)


def _category_for(services: list[str]) -> str:
    if "opioid_treatment_program" in services:
        return "OTP"
    if "residential" in services:
        return "residential"
    if "recovery_housing" in services:
        return "recovery_residence"
    return "outpatient"


def _metadata(page_texts: list[str]) -> tuple[datetime, datetime]:
    intro = "\n".join(page_texts[:5])
    data_match = re.search(r"Data Updated\s+(\d{1,2}/\d{1,2}/\d{2,4})", intro, re.I)
    directory_match = re.search(
        r"Directory Updated\s+(\d{1,2}/\d{1,2}/\d{2,4})", intro, re.I
    )
    if not data_match or not directory_match:
        raise SourceStructureError("Directory PDF is missing its data/publication dates")
    return parse_source_date(data_match.group(1)), parse_source_date(directory_match.group(1))


def parse_directory_pages(
    page_texts: list[str], source_url: str, checksum: str = "fixture"
) -> ScrapeBatch:
    data_updated_at, directory_updated_at = _metadata(page_texts)
    entries = []
    for text in page_texts:
        entry = _parse_page(text)
        if entry is not None:
            entries.append(entry)
    if not entries:
        raise SourceStructureError("Directory PDF contained no provider records")

    aggregates: dict[str, _FacilityAggregate] = {}
    for entry in entries:
        key = f"{normalized_key(entry.name)}|{normalized_key(entry.address)}"
        aggregate = aggregates.setdefault(
            key,
            _FacilityAggregate(
                entry.name,
                entry.address,
                entry.city,
                entry.state,
                entry.postal_code,
            ),
        )
        aggregate.phones.update([entry.phone] if entry.phone else [])
        aggregate.websites.update([entry.website] if entry.website else [])
        aggregate.modalities.update(entry.modalities)
        aggregate.populations.update(entry.populations)
        aggregate.languages.update(entry.languages)
        aggregate.telehealth.update(entry.telehealth)
        aggregate.accessibility.update(entry.accessibility)
        aggregate.panel_statuses.add(entry.panel_status)

    warnings: list[str] = []
    resources: list[NormalizedResource] = []
    for key, aggregate in aggregates.items():
        known_statuses = aggregate.panel_statuses - {"unknown"}
        if not known_statuses:
            panel_status = "unknown"
        elif len(known_statuses) == 1:
            panel_status = next(iter(known_statuses))
        else:
            panel_status = "mixed"
        if len(aggregate.phones) > 1:
            warnings.append(f"{aggregate.name}: multiple office phone values")
        if len(aggregate.websites) > 1:
            warnings.append(f"{aggregate.name}: multiple website values")
        services = _services_for_modalities(aggregate.modalities)
        category = _category_for(services)
        external_hash = sha256(key.encode()).hexdigest()[:24]
        external_id = f"scc-directory-{external_hash}"
        claims = [
            SourceClaim(
                field="medi_cal_panel_status",
                value=panel_status,
                observed_at=data_updated_at,
                method="directory_import",
                source=SOURCE_LABEL,
                source_url=source_url,
                source_record_id=external_id,
                confidence="medium",
            )
        ]
        resources.append(
            NormalizedResource(
                external_id=external_id,
                name=aggregate.name,
                category=category,
                address=aggregate.address,
                city=aggregate.city,
                state=aggregate.state,
                postal_code=aggregate.postal_code,
                phone=next(iter(sorted(aggregate.phones)), ""),
                website=next(iter(sorted(aggregate.websites)), ""),
                services=services,
                populations=unique_sorted(aggregate.populations),
                insurance=["Drug Medi-Cal"],
                languages=unique_sorted(aggregate.languages),
                modalities=unique_sorted(aggregate.modalities),
                telehealth=unique_sorted(aggregate.telehealth),
                accessibility=unique_sorted(aggregate.accessibility),
                cadence_days=7 if category in {"OTP", "residential", "recovery_residence"} else 30,
                claims=claims,
            )
        )

    return ScrapeBatch(
        source=SOURCE,
        source_url=source_url,
        checksum=checksum,
        resources=sorted(resources, key=lambda item: item.name.casefold()),
        source_published_at=directory_updated_at,
        warnings=warnings,
    )


def scrape_directory(client: httpx.Client | None = None) -> ScrapeBatch:
    owns_client = client is None
    client = client or httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(45),
        headers={"User-Agent": USER_AGENT},
    )
    try:
        landing_response = client.get(LANDING_URL)
        discovery_warnings: list[str] = []
        if landing_response.status_code == 403:
            pdf_url = CANONICAL_PDF_FALLBACK_URL
            discovery_warnings.append(
                "County landing page blocked automated access; used its canonical "
                "unversioned English SUD PDF endpoint"
            )
        else:
            landing_response.raise_for_status()
            pdf_url = discover_pdf_url(landing_response.text, str(landing_response.url))
        pdf_response = client.get(pdf_url)
        pdf_response.raise_for_status()
        pdf_bytes = pdf_response.content
        content_type = pdf_response.headers.get("content-type", "").lower()
        allowed_types = {"application/pdf", "application/octet-stream"}
        media_type = content_type.split(";", 1)[0]
        if media_type not in allowed_types or not pdf_bytes.startswith(b"%PDF"):
            raise SourceStructureError("County directory link did not return a PDF")
        checksum = sha256(pdf_bytes).hexdigest()
        with pdfplumber.open(BytesIO(pdf_bytes)) as document:
            if not document.pages:
                raise SourceStructureError("County directory PDF contains no pages")
            representative_indexes = sorted(
                {0, len(document.pages) // 2, max(0, len(document.pages) - 1)}
            )
            for index in representative_indexes:
                rendered = document.pages[index].to_image(resolution=36).original
                extrema = rendered.convert("L").getextrema()
                if extrema is None or extrema == (255, 255):
                    raise SourceStructureError(
                        f"Rendered directory page {index + 1} appears blank"
                    )
            page_texts = [page.extract_text() or "" for page in document.pages]
        batch = parse_directory_pages(page_texts, str(pdf_response.url), checksum)
        batch.warnings[0:0] = discovery_warnings
        return batch
    finally:
        if owns_client:
            client.close()
