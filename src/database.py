from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine

from src import models  # noqa: F401  (register tables with SQLModel metadata)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "navigator.db"

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


def init_db() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    SQLModel.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine)
