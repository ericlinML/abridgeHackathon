"""Pre-demo sanity check: reset the DB and assert the exact demo state.

Run before every rehearsal / the live demo:  uv run python scripts/check_demo.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import select  # noqa: E402

from src import status  # noqa: E402
from src.database import get_session  # noqa: E402
from src.models import Resource, VerificationEvent  # noqa: E402
from src.seed import seed  # noqa: E402


def main() -> None:
    print(seed(reset=True))
    with get_session() as s:
        resources = s.exec(select(Resource)).all()
        pairs = []
        for r in resources:
            events = s.exec(
                select(VerificationEvent).where(VerificationEvent.resource_id == r.id)
            ).all()
            pairs.append((r, list(events)))

    moud = [(r, ev) for r, ev in pairs if status.matches_search(r, "MOUD")]
    states = [status.resource_state(r, ev) for r, ev in moud]
    counts = {st: states.count(st) for st in set(states)}
    print(f"\nMOUD search results: {len(moud)} resources -> {counts}")
    for r, ev in moud:
        st = status.resource_state(r, ev)
        lv = status.last_verified(ev)
        print(f"  [{st:>11}] {r.name}  (last verified {lv:%Y-%m-%d}, q{r.cadence_days}d)")

    queue = status.due_queue(pairs)
    print(f"\nDue queue ({len(queue)} resources):")
    for r, ev in queue[:10]:
        overdue_by = status.next_due(r, ev)
        print(f"  {'★' if r.priority_flag else ' '} {r.name}  (due {overdue_by:%Y-%m-%d})")

    assert len(moud) == 7, f"expected 7 MOUD results, got {len(moud)}"
    assert counts.get(status.FRESH) == 3, f"expected 3 fresh, got {counts}"
    assert counts.get(status.CONFLICTING) == 2, f"expected 2 conflicting, got {counts}"
    assert counts.get(status.OVERDUE) == 2, f"expected 2 overdue, got {counts}"
    print("\n✅ Demo state verified: 7 results — 3 fresh / 2 conflicting / 2 overdue")


if __name__ == "__main__":
    main()
