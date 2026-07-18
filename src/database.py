from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine, select

from src import models  # noqa: F401  (register tables with SQLModel metadata)
from src.models import Resource, VerificationEvent

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "navigator.db"

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def init_db() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    SQLModel.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine)


def fetch_pairs(
    session: Session,
) -> list[tuple[Resource, list[VerificationEvent]]]:
    """All resources with their full event history, for status computation."""
    pairs = []
    for resource in session.exec(select(Resource)).all():
        events = session.exec(
            select(VerificationEvent).where(
                VerificationEvent.resource_id == resource.id
            )
        ).all()
        pairs.append((resource, list(events)))
    return pairs
