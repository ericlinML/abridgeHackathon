"""Load data/resources.json into SQLite.

`python -m src.seed --reset` restores pristine demo state: event timestamps are
materialized relative to *now* from each event's `days_ago`, so a reset right
before the demo always reproduces the exact 3-fresh / 2-conflicting / 2-overdue
split regardless of the calendar date.
"""

import argparse
import json
from datetime import datetime, timedelta

from sqlmodel import SQLModel, select

from src.database import DATA_DIR, engine, get_session, init_db
from src.models import Resource, VerificationEvent

RESOURCES_JSON = DATA_DIR / "resources.json"

RESOURCE_KEYS = [
    "name", "category", "address", "city", "phone", "website",
    "services", "populations", "insurance", "cadence_days", "sim_outreach",
]


def seed(reset: bool = False) -> str:
    init_db()
    if reset:
        SQLModel.metadata.drop_all(engine)
        SQLModel.metadata.create_all(engine)
    now = datetime.now()
    with get_session() as s:
        if s.exec(select(Resource)).first() is not None:
            return "already seeded (use --reset to restore demo state)"
        items = json.loads(RESOURCES_JSON.read_text())
        for item in items:
            resource = Resource(**{k: item[k] for k in RESOURCE_KEYS})
            s.add(resource)
            s.flush()
            for h in item["history"]:
                s.add(
                    VerificationEvent(
                        resource_id=resource.id,
                        field=h["field"],
                        value=h["value"],
                        method=h["method"],
                        outcome=h.get("outcome", "answered"),
                        source=h["source"],
                        confidence=h.get("confidence", "medium"),
                        transcript=h.get("transcript"),
                        created_at=now - timedelta(days=h["days_ago"]),
                    )
                )
        s.commit()
        return f"seeded {len(items)} resources"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset", action="store_true", help="wipe and restore pristine demo state"
    )
    args = parser.parse_args()
    print(seed(reset=args.reset))


if __name__ == "__main__":
    main()
