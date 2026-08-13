"""Source-neutral types shared by the ingestion adapters and importer."""

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256


@dataclass(frozen=True)
class SourceClaim:
    field: str
    value: str
    observed_at: datetime
    method: str
    source: str
    source_url: str
    source_record_id: str
    confidence: str = "medium"


@dataclass
class NormalizedResource:
    external_id: str
    name: str
    category: str
    address: str
    city: str
    state: str = "CA"
    postal_code: str = ""
    phone: str = ""
    website: str = ""
    services: list[str] = field(default_factory=list)
    populations: list[str] = field(default_factory=list)
    insurance: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    modalities: list[str] = field(default_factory=list)
    telehealth: list[str] = field(default_factory=list)
    accessibility: list[str] = field(default_factory=list)
    cadence_days: int = 30
    source_active: bool = True
    allow_name_only_match: bool = False
    claims: list[SourceClaim] = field(default_factory=list)

    def payload_hash(self) -> str:
        payload = asdict(self)
        encoded = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            default=lambda value: value.isoformat()
            if isinstance(value, datetime)
            else str(value),
        )
        return sha256(encoded.encode()).hexdigest()


@dataclass
class ScrapeBatch:
    source: str
    source_url: str
    checksum: str
    resources: list[NormalizedResource]
    source_published_at: datetime | None = None
    warnings: list[str] = field(default_factory=list)
    quarantined_count: int = 0


class SourceStructureError(RuntimeError):
    """Raised when a source loads but no longer matches its expected contract."""
