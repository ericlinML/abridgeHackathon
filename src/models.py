"""Database models for imported resources and their evidence trails."""

from datetime import datetime

from sqlalchemy import UniqueConstraint
from sqlmodel import JSON, Column, Field, SQLModel


class Resource(SQLModel, table=True):
    # extend_existing lets Streamlit hot-reload re-import models without
    # "Table already defined" errors against the shared metadata.
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    name: str
    category: str  # OTP | outpatient | residential | recovery_residence | peer_support
    address: str
    city: str
    state: str = "CA"
    postal_code: str = ""
    phone: str
    website: str = ""
    services: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    populations: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    insurance: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    languages: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    modalities: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    telehealth: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    accessibility: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # How often this resource should be re-verified (7 = bed/slot-volatile).
    cadence_days: int = 30
    # Set by the agent's prioritize_verification tool; cleared after a cycle run.
    priority_flag: bool = False
    is_active: bool = Field(default=True, index=True)
    retired_at: datetime | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)


class ImportRun(SQLModel, table=True):
    """Audit record for one source fetch and import attempt."""

    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    status: str = Field(index=True)  # running | succeeded | failed
    dry_run: bool = False
    started_at: datetime = Field(default_factory=datetime.now, index=True)
    completed_at: datetime | None = None
    source_published_at: datetime | None = None
    checksum: str = ""
    records_seen: int = 0
    resources_created: int = 0
    resources_updated: int = 0
    events_appended: int = 0
    resources_retired: int = 0
    quarantined_count: int = 0
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    error: str = ""


class ResourceSource(SQLModel, table=True):
    """Stable link between one normalized resource and an external record."""

    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_resource_source_record"),
        {"extend_existing": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    resource_id: int = Field(foreign_key="resource.id", index=True)
    source: str = Field(index=True)
    external_id: str = Field(index=True)
    source_url: str
    payload_hash: str
    first_seen_at: datetime = Field(default_factory=datetime.now)
    last_seen_at: datetime = Field(default_factory=datetime.now, index=True)
    consecutive_misses: int = 0
    is_active: bool = Field(default=True, index=True)


class VerificationEvent(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    resource_id: int = Field(foreign_key="resource.id", index=True)
    import_run_id: int | None = Field(default=None, foreign_key="importrun.id", index=True)
    field: str
    value: str
    method: str
    outcome: str = "answered"  # answered | no_answer
    source: str
    confidence: str = "medium"  # low | medium | high
    source_url: str = ""
    source_record_id: str = ""
    transcript: str | None = None
    observed_at: datetime = Field(default_factory=datetime.now, index=True)
    created_at: datetime = Field(index=True)


class HumanNote(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    resource_id: int = Field(foreign_key="resource.id", index=True)
    author_role: str
    content: str
    created_at: datetime = Field(default_factory=datetime.now)
