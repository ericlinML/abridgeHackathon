"""Database models.

VerificationEvent is the append-only source of truth for operational facts
(availability, intake hours, insurance acceptance). Resource holds the
slowly-changing directory data plus the per-resource check cadence.
"""

from datetime import datetime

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
    phone: str
    website: str = ""
    services: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    populations: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    insurance: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # How often this resource should be re-verified (7 = bed/slot-volatile).
    cadence_days: int = 30
    # Set by the agent's prioritize_verification tool; cleared after a cycle run.
    priority_flag: bool = False
    # Hidden demo ground truth consumed by the simulated outreach adapter:
    # {"transcript": str, "outcome": "answered"|"no_answer", "fields": {...}}
    sim_outreach: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=datetime.now)


class VerificationEvent(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    resource_id: int = Field(foreign_key="resource.id", index=True)
    field: str  # accepting_new_patients | intake_hours | va_community_care | contact_attempt
    value: str
    method: str  # directory_import | phone_simulated | email_simulated
    outcome: str = "answered"  # answered | no_answer
    source: str
    confidence: str = "medium"  # low | medium | high
    transcript: str | None = None
    created_at: datetime = Field(index=True)


class HumanNote(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    resource_id: int = Field(foreign_key="resource.id", index=True)
    author_role: str
    content: str
    created_at: datetime = Field(default_factory=datetime.now)
