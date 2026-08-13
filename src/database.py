import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine, select

from src import models  # noqa: F401  (register tables with SQLModel metadata)
from src.models import Resource, VerificationEvent

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "navigator.db"

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def _is_legacy_demo_database(path: Path) -> bool:
    """Return whether the SQLite file predates the real-source schema."""
    if not path.exists() or path.stat().st_size == 0:
        return False
    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "resource" not in tables:
            return False
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(resource)")
        }
    return "is_active" not in columns or "resourcesource" not in tables


def archive_legacy_database() -> Path | None:
    """Move the demo database aside before creating the real-source schema."""
    if not _is_legacy_demo_database(DB_PATH):
        return None
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    archive_path = DATA_DIR / f"navigator.demo-{timestamp}.db"
    engine.dispose()
    shutil.move(DB_PATH, archive_path)
    return archive_path


def init_db() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    archive_legacy_database()
    SQLModel.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine)


def fetch_pairs(
    session: Session,
) -> list[tuple[Resource, list[VerificationEvent]]]:
    """Active resources with their full event history, for status computation."""
    pairs = []
    for resource in session.exec(select(Resource).where(Resource.is_active)).all():
        events = session.exec(
            select(VerificationEvent).where(
                VerificationEvent.resource_id == resource.id
            )
        ).all()
        pairs.append((resource, list(events)))
    return pairs
