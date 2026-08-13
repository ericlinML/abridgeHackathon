"""Transactional, idempotent application of normalized external-source batches."""

from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, select

from src.database import engine as default_engine
from src.database import init_db
from src.ingestion.capacity import SOURCE as CAPACITY_SOURCE
from src.ingestion.directory import SOURCE as DIRECTORY_SOURCE
from src.ingestion.normalization import clean_text, normalized_key, phone_digits, unique_sorted
from src.ingestion.types import NormalizedResource, ScrapeBatch
from src.models import ImportRun, Resource, ResourceSource, VerificationEvent


@dataclass
class ImportStats:
    source: str
    records_seen: int = 0
    resources_created: int = 0
    resources_updated: int = 0
    events_appended: int = 0
    resources_retired: int = 0
    quarantined_count: int = 0
    warnings: list[str] | None = None
    dry_run: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _matching_resource(
    incoming: NormalizedResource,
    resources: list[Resource],
    *,
    phone_is_unique: bool,
) -> Resource | None:
    incoming_phone = phone_digits(incoming.phone)
    if incoming_phone and phone_is_unique:
        phone_matches = [item for item in resources if phone_digits(item.phone) == incoming_phone]
        if len(phone_matches) == 1:
            return phone_matches[0]

    incoming_name = normalized_key(incoming.name)
    incoming_address = normalized_key(incoming.address)
    if incoming_name and incoming_address:
        location_matches = [
            item
            for item in resources
            if normalized_key(item.name) == incoming_name
            and normalized_key(item.address) == incoming_address
        ]
        if len(location_matches) == 1:
            return location_matches[0]

    if incoming.allow_name_only_match and incoming_name:
        name_matches = [item for item in resources if normalized_key(item.name) == incoming_name]
        if len(name_matches) == 1:
            return name_matches[0]
    return None


def _assign_resource_fields(
    resource: Resource, incoming: NormalizedResource, authoritative: bool, now: datetime
) -> bool:
    changed = False
    scalar_fields = [
        "name",
        "category",
        "address",
        "city",
        "state",
        "postal_code",
        "phone",
        "website",
        "cadence_days",
    ]
    for field_name in scalar_fields:
        current = getattr(resource, field_name)
        new_value = getattr(incoming, field_name)
        should_assign = authoritative or (not current and bool(new_value))
        if should_assign and current != new_value:
            setattr(resource, field_name, new_value)
            changed = True

    list_fields = [
        "services",
        "populations",
        "insurance",
        "languages",
        "modalities",
        "telehealth",
        "accessibility",
    ]
    for field_name in list_fields:
        current = list(getattr(resource, field_name))
        incoming_values = list(getattr(incoming, field_name))
        merged = incoming_values if authoritative else unique_sorted(current + incoming_values)
        if current != merged:
            setattr(resource, field_name, merged)
            changed = True
    if changed:
        resource.updated_at = now
    return changed


def _event_exists(session: Session, resource_id: int, claim) -> bool:
    statement = select(VerificationEvent).where(
        VerificationEvent.resource_id == resource_id,
        VerificationEvent.field == claim.field,
        VerificationEvent.value == claim.value,
        VerificationEvent.method == claim.method,
        VerificationEvent.source_record_id == claim.source_record_id,
        VerificationEvent.observed_at == claim.observed_at,
    )
    return session.exec(statement).first() is not None


def apply_batch(
    batch: ScrapeBatch,
    *,
    db_engine: Engine = default_engine,
    import_run_id: int | None = None,
    dry_run: bool = False,
) -> ImportStats:
    """Apply one complete source snapshot, rolling back entirely on failure."""
    now = datetime.now()
    stats = ImportStats(
        source=batch.source,
        records_seen=len(batch.resources),
        quarantined_count=batch.quarantined_count,
        warnings=list(batch.warnings),
        dry_run=dry_run,
    )
    with Session(db_engine) as session:
        resources = list(session.exec(select(Resource)).all())
        source_mappings = list(
            session.exec(select(ResourceSource).where(ResourceSource.source == batch.source)).all()
        )
        mappings_by_external_id = {item.external_id: item for item in source_mappings}
        seen_external_ids: set[str] = set()
        affected_resource_ids: set[int] = set()
        updated_resource_ids: set[int] = set()
        incoming_phone_counts: dict[str, int] = {}
        for incoming in batch.resources:
            phone = phone_digits(incoming.phone)
            if phone:
                incoming_phone_counts[phone] = incoming_phone_counts.get(phone, 0) + 1

        for incoming in batch.resources:
            mapping = mappings_by_external_id.get(incoming.external_id)
            resource = session.get(Resource, mapping.resource_id) if mapping else None
            if resource is None:
                incoming_phone = phone_digits(incoming.phone)
                resource = _matching_resource(
                    incoming,
                    resources,
                    phone_is_unique=(
                        bool(incoming_phone)
                        and incoming_phone_counts.get(incoming_phone) == 1
                    ),
                )
            if resource is None and batch.source == CAPACITY_SOURCE:
                phone = phone_digits(incoming.phone)
                has_usable_address = bool(clean_text(incoming.address))
                has_unique_phone = bool(phone) and incoming_phone_counts.get(phone) == 1
                if not has_usable_address and not has_unique_phone:
                    stats.quarantined_count += 1
                    stats.warnings = stats.warnings or []
                    stats.warnings.append(
                        f"{incoming.name}: capacity record has no usable address or unique phone"
                    )
                    continue
            seen_external_ids.add(incoming.external_id)
            if resource is None:
                resource = Resource(
                    name=incoming.name,
                    category=incoming.category,
                    address=incoming.address,
                    city=incoming.city,
                    state=incoming.state,
                    postal_code=incoming.postal_code,
                    phone=incoming.phone,
                    website=incoming.website,
                    services=unique_sorted(incoming.services),
                    populations=unique_sorted(incoming.populations),
                    insurance=unique_sorted(incoming.insurance),
                    languages=unique_sorted(incoming.languages),
                    modalities=unique_sorted(incoming.modalities),
                    telehealth=unique_sorted(incoming.telehealth),
                    accessibility=unique_sorted(incoming.accessibility),
                    cadence_days=incoming.cadence_days,
                    is_active=incoming.source_active,
                    created_at=now,
                    updated_at=now,
                )
                session.add(resource)
                session.flush()
                resources.append(resource)
                stats.resources_created += 1
            elif _assign_resource_fields(
                resource, incoming, batch.source == DIRECTORY_SOURCE, now
            ):
                session.add(resource)
                updated_resource_ids.add(resource.id)

            assert resource.id is not None
            affected_resource_ids.add(resource.id)
            payload_hash = incoming.payload_hash()
            if mapping is None:
                mapping = ResourceSource(
                    resource_id=resource.id,
                    source=batch.source,
                    external_id=incoming.external_id,
                    source_url=batch.source_url,
                    payload_hash=payload_hash,
                    first_seen_at=now,
                    last_seen_at=now,
                    is_active=incoming.source_active,
                )
            else:
                if mapping.payload_hash != payload_hash:
                    updated_resource_ids.add(resource.id)
                mapping.source_url = batch.source_url
                mapping.payload_hash = payload_hash
                mapping.last_seen_at = now
                mapping.consecutive_misses = 0
                mapping.is_active = incoming.source_active
            session.add(mapping)

            for claim in incoming.claims:
                if _event_exists(session, resource.id, claim):
                    continue
                session.add(
                    VerificationEvent(
                        resource_id=resource.id,
                        import_run_id=import_run_id,
                        field=claim.field,
                        value=claim.value,
                        method=claim.method,
                        outcome="answered",
                        source=claim.source,
                        confidence=claim.confidence,
                        source_url=claim.source_url,
                        source_record_id=claim.source_record_id,
                        observed_at=claim.observed_at,
                        created_at=now,
                    )
                )
                stats.events_appended += 1

        for mapping in source_mappings:
            if mapping.external_id in seen_external_ids:
                continue
            mapping.consecutive_misses += 1
            if mapping.consecutive_misses >= 2:
                mapping.is_active = False
            session.add(mapping)
            affected_resource_ids.add(mapping.resource_id)

        session.flush()
        for resource_id in affected_resource_ids:
            resource = session.get(Resource, resource_id)
            if resource is None:
                continue
            mappings = session.exec(
                select(ResourceSource).where(ResourceSource.resource_id == resource_id)
            ).all()
            should_be_active = any(item.is_active for item in mappings)
            if resource.is_active and not should_be_active:
                resource.is_active = False
                resource.retired_at = now
                resource.updated_at = now
                stats.resources_retired += 1
                session.add(resource)
            elif not resource.is_active and should_be_active:
                resource.is_active = True
                resource.retired_at = None
                resource.updated_at = now
                session.add(resource)

        stats.resources_updated = len(updated_resource_ids)
        if import_run_id is not None:
            run = session.get(ImportRun, import_run_id)
            if run is None:
                raise RuntimeError(f"ImportRun {import_run_id} disappeared")
            run.status = "succeeded"
            run.completed_at = now
            run.source_published_at = batch.source_published_at
            run.checksum = batch.checksum
            run.records_seen = stats.records_seen
            run.resources_created = stats.resources_created
            run.resources_updated = stats.resources_updated
            run.events_appended = stats.events_appended
            run.resources_retired = stats.resources_retired
            run.quarantined_count = stats.quarantined_count
            run.warnings = stats.warnings or []
            session.add(run)

        if dry_run:
            session.rollback()
        else:
            session.commit()
    return stats


def prepare_database(db_engine: Engine = default_engine) -> None:
    if db_engine is default_engine:
        init_db()
    else:
        SQLModel.metadata.create_all(db_engine)
