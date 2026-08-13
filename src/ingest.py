"""CLI for scheduled Santa Clara County resource ingestion.

Examples:
    uv run python -m src.ingest --source all
    uv run python -m src.ingest --source capacity --dry-run
"""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.engine import Engine
from sqlmodel import Session

from src.database import engine as default_engine
from src.importer import ImportStats, apply_batch, prepare_database
from src.ingestion.capacity import scrape_capacity
from src.ingestion.directory import scrape_directory
from src.ingestion.types import ScrapeBatch
from src.models import ImportRun

SCRAPERS: dict[str, Callable[[], ScrapeBatch]] = {
    "directory": scrape_directory,
    "capacity": scrape_capacity,
}


def _failed_run(db_engine: Engine, run_id: int, error: Exception) -> None:
    with Session(db_engine) as session:
        run = session.get(ImportRun, run_id)
        if run is not None:
            run.status = "failed"
            run.completed_at = datetime.now()
            run.error = f"{type(error).__name__}: {error}"
            session.add(run)
            session.commit()


def run_source(
    source: str,
    *,
    dry_run: bool = False,
    db_engine: Engine = default_engine,
    scraper: Callable[[], ScrapeBatch] | None = None,
) -> ImportStats:
    if source not in SCRAPERS:
        raise ValueError(f"Unknown source: {source}")
    prepare_database(db_engine)
    scraper = scraper or SCRAPERS[source]
    run_id: int | None = None
    if not dry_run:
        with Session(db_engine) as session:
            run = ImportRun(source=source, status="running", started_at=datetime.now())
            session.add(run)
            session.commit()
            session.refresh(run)
            run_id = run.id
    try:
        batch = scraper()
        return apply_batch(
            batch,
            db_engine=db_engine,
            import_run_id=run_id,
            dry_run=dry_run,
        )
    except Exception as exc:
        if run_id is not None:
            _failed_run(db_engine, run_id, exc)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", choices=["directory", "capacity", "all"], required=True
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="fetch and validate without committing"
    )
    args = parser.parse_args()
    sources = list(SCRAPERS) if args.source == "all" else [args.source]
    results = []
    try:
        for source in sources:
            results.append(run_source(source, dry_run=args.dry_run).to_dict())
    except Exception as exc:
        print(f"Import failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
