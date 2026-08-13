from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from src.importer import apply_batch
from src.ingest import run_source
from src.ingestion.capacity import SOURCE as CAPACITY_SOURCE
from src.ingestion.directory import SOURCE as DIRECTORY_SOURCE
from src.ingestion.types import NormalizedResource, ScrapeBatch, SourceClaim
from src.models import HumanNote, ImportRun, Resource, ResourceSource, VerificationEvent

OBSERVED = datetime(2026, 6, 15)


@pytest.fixture
def db_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def _claim(external_id: str, value: str = "accepting") -> SourceClaim:
    return SourceClaim(
        field="medi_cal_panel_status",
        value=value,
        observed_at=OBSERVED,
        method="directory_import",
        source="County directory",
        source_url="https://files.santaclaracounty.gov/directory.pdf",
        source_record_id=external_id,
    )


def _resource(
    external_id: str,
    name: str,
    phone: str,
    address: str,
    *,
    claims: list[SourceClaim] | None = None,
) -> NormalizedResource:
    return NormalizedResource(
        external_id=external_id,
        name=name,
        category="outpatient",
        address=address,
        city="San Jose" if address else "",
        postal_code="95112" if address else "",
        phone=phone,
        services=["outpatient_SUD"],
        insurance=["Drug Medi-Cal"],
        claims=claims if claims is not None else [_claim(external_id)],
    )


def _batch(*resources: NormalizedResource, source: str = DIRECTORY_SOURCE) -> ScrapeBatch:
    return ScrapeBatch(
        source=source,
        source_url="https://files.santaclaracounty.gov/directory.pdf",
        checksum="fixture",
        resources=list(resources),
        source_published_at=OBSERVED,
    )


def test_repeated_import_is_idempotent_and_preserves_human_notes(db_engine):
    original = _resource(
        "directory-1", "Serenity Recovery", "(408) 200-1000", "123 Main Street"
    )
    first = apply_batch(_batch(original), db_engine=db_engine)
    with Session(db_engine) as session:
        resource = session.exec(select(Resource)).one()
        session.add(
            HumanNote(
                resource_id=resource.id,
                author_role="social worker",
                content="Known referral partner",
            )
        )
        session.commit()

    second = apply_batch(_batch(original), db_engine=db_engine)

    assert first.resources_created == 1
    assert first.events_appended == 1
    assert second.resources_created == 0
    assert second.resources_updated == 0
    assert second.events_appended == 0
    with Session(db_engine) as session:
        assert len(session.exec(select(Resource)).all()) == 1
        assert len(session.exec(select(ResourceSource)).all()) == 1
        assert len(session.exec(select(VerificationEvent)).all()) == 1
        assert session.exec(select(HumanNote)).one().content == "Known referral partner"


def test_capacity_matches_directory_by_unique_normalized_phone(db_engine):
    directory = _resource(
        "directory-1", "Serenity Recovery", "(408) 200-1000", "123 Main Street"
    )
    apply_batch(_batch(directory), db_engine=db_engine)
    capacity = NormalizedResource(
        external_id="capacity-1",
        name="Serenity Recovery LLC",
        category="residential",
        address="",
        city="",
        phone="408-200-1000",
        claims=[],
    )

    stats = apply_batch(
        _batch(capacity, source=CAPACITY_SOURCE), db_engine=db_engine
    )

    assert stats.resources_created == 0
    with Session(db_engine) as session:
        mappings = session.exec(select(ResourceSource)).all()
        assert len(mappings) == 2
        assert len({mapping.resource_id for mapping in mappings}) == 1


def test_shared_phone_does_not_collapse_distinct_directory_locations(db_engine):
    first = _resource(
        "directory-1", "Healthright", "4082713900", "1340 Tully Road"
    )
    second = _resource(
        "directory-2", "Healthright", "4082713900", "1835 Cunningham Avenue"
    )

    apply_batch(_batch(first, second), db_engine=db_engine)

    with Session(db_engine) as session:
        resources = session.exec(select(Resource)).all()
        assert {resource.address for resource in resources} == {
            "1340 Tully Road",
            "1835 Cunningham Avenue",
        }


def test_unmatched_capacity_without_address_or_unique_phone_is_quarantined(db_engine):
    first = NormalizedResource(
        external_id="capacity-1",
        name="One",
        category="residential",
        address="",
        city="",
        phone="4082001000",
        claims=[],
    )
    second = NormalizedResource(
        external_id="capacity-2",
        name="Two",
        category="residential",
        address="",
        city="",
        phone="4082001000",
        claims=[],
    )

    stats = apply_batch(
        _batch(first, second, source=CAPACITY_SOURCE), db_engine=db_engine
    )

    assert stats.quarantined_count == 2
    with Session(db_engine) as session:
        assert session.exec(select(Resource)).all() == []


def test_source_mapping_retires_after_two_complete_omissions(db_engine):
    first = _resource("directory-1", "One", "4082001000", "1 Main Street")
    second = _resource("directory-2", "Two", "4082001001", "2 Main Street")
    apply_batch(_batch(first, second), db_engine=db_engine)

    apply_batch(_batch(second), db_engine=db_engine)
    with Session(db_engine) as session:
        mapping = session.exec(
            select(ResourceSource).where(ResourceSource.external_id == "directory-1")
        ).one()
        resource = session.get(Resource, mapping.resource_id)
        assert mapping.consecutive_misses == 1
        assert mapping.is_active
        assert resource is not None and resource.is_active

    apply_batch(_batch(second), db_engine=db_engine)
    with Session(db_engine) as session:
        mapping = session.exec(
            select(ResourceSource).where(ResourceSource.external_id == "directory-1")
        ).one()
        resource = session.get(Resource, mapping.resource_id)
        assert mapping.consecutive_misses == 2
        assert not mapping.is_active
        assert resource is not None and not resource.is_active
        assert resource.retired_at is not None


def test_apply_rolls_back_whole_snapshot_on_database_failure(db_engine):
    prior = _resource("prior", "Prior", "4082001000", "1 Main Street")
    apply_batch(_batch(prior), db_engine=db_engine)
    duplicate_a = _resource("duplicate", "A", "4082001001", "2 Main Street")
    duplicate_b = _resource("duplicate", "B", "4082001002", "3 Main Street")

    with pytest.raises(IntegrityError):
        apply_batch(_batch(duplicate_a, duplicate_b), db_engine=db_engine)

    with Session(db_engine) as session:
        resources = session.exec(select(Resource)).all()
        mappings = session.exec(select(ResourceSource)).all()
        assert [resource.name for resource in resources] == ["Prior"]
        assert [mapping.external_id for mapping in mappings] == ["prior"]


def test_failed_scrape_records_import_run_and_keeps_prior_snapshot(db_engine):
    prior = _resource("prior", "Prior", "4082001000", "1 Main Street")
    apply_batch(_batch(prior), db_engine=db_engine)

    def fail_scrape():
        raise RuntimeError("forced source failure")

    with pytest.raises(RuntimeError, match="forced source failure"):
        run_source("directory", db_engine=db_engine, scraper=fail_scrape)

    with Session(db_engine) as session:
        assert session.exec(select(Resource)).one().name == "Prior"
        run = session.exec(select(ImportRun)).one()
        assert run.status == "failed"
        assert "forced source failure" in run.error


def test_dry_run_validates_without_writing(db_engine):
    resource = _resource("directory-1", "One", "4082001000", "1 Main Street")

    stats = apply_batch(_batch(resource), db_engine=db_engine, dry_run=True)

    assert stats.dry_run
    with Session(db_engine) as session:
        assert session.exec(select(Resource)).all() == []
