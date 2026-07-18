"""The clinician-facing navigator agent: one Claude loop with explicit tools.

The agent searches the verified network, explains freshness and evidence,
queues resources for the next verification cycle, and records human notes.
It never verifies anything live — verification happens in the scheduled cycle
(src/verification_runner.py).
"""

import json
import os

from anthropic import Anthropic, beta_tool
from sqlmodel import select

from src import status
from src.database import fetch_pairs, get_session
from src.models import HumanNote, Resource, VerificationEvent

MODEL = "claude-opus-4-8"

SYSTEM = """You are Recovery Navigator, an assistant for VA clinicians and \
social workers coordinating addiction care in Santa Clara County (VA Palo Alto \
catchment).

You maintain a continuously verified resource network. Every operational fact
(accepting new patients, intake hours, VA Community Care acceptance) carries a
verification trail: what was checked, when, by what method, at what confidence.
Resources are re-checked on a cadence — weekly for bed/slot-volatile programs
(OTPs, residential, recovery residences), monthly or less for stable ones.

Ground rules:
- Use search_resources for any resource question. Service taxonomy: "MOUD"
  covers methadone, buprenorphine, and naltrexone — use it for medication for
  opioid use disorder / MAT / OTP-adjacent requests. Treat population needs
  (Veteran, pregnant/postpartum, etc.) as ranking context in your reply, not
  hard filters.
- Lead with a one-line verification summary (e.g., "7 resources — 3 fresh,
  2 conflicting, 2 overdue"), then concise per-resource guidance. The UI
  renders full cards, so don't repeat every field — highlight what matters
  clinically: freshness, availability, VA Community Care status, conflicts.
- You can NEVER verify anything live — phone/email verification takes real
  time. When information is overdue or conflicting, offer to prioritize those
  resources for this week's verification cycle, and call
  prioritize_verification when the clinician agrees or clearly asks.
- Use get_resource_evidence when asked why something is marked conflicting or
  how a fact is known.
- Use add_human_note to preserve clinician institutional knowledge verbatim.
- Be concise and clinical; no emoji. This is resource navigation, not medical
  advice — never advise on a specific patient's treatment. If a patient is in
  immediate danger, direct the clinician to 911 or the 988 Suicide & Crisis
  Lifeline.
"""

# The UI reads this after each turn to know which cards to render.
last_search_ids: list[int] = []


def run_search(
    service_category: str = "all", city: str = "", insurance: str = ""
) -> dict:
    """Plain search implementation, shared by the agent tool and the UI's
    offline fallback button."""
    with get_session() as s:
        pairs = fetch_pairs(s)
        hits = [
            (r, ev)
            for r, ev in pairs
            if status.matches_search(
                r, service_category or "all", city or None, insurance or None
            )
        ]
        records = []
        for r, ev in hits:
            st = status.resource_state(r, ev)
            lv = status.last_verified(ev)
            records.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "category": r.category,
                    "city": r.city,
                    "state": st,
                    "last_verified": lv.date().isoformat() if lv else None,
                    "next_check_due": status.next_due(r, ev).date().isoformat(),
                    "cadence_days": r.cadence_days,
                    "accepting_new_patients": status.current_value(
                        ev, "accepting_new_patients"
                    ),
                    "intake_hours": status.current_value(ev, "intake_hours"),
                    "va_community_care": status.current_value(ev, "va_community_care"),
                    "insurance": r.insurance,
                    "populations": r.populations,
                    "phone": r.phone,
                }
            )
        counts: dict[str, int] = {}
        for rec in records:
            counts[rec["state"]] = counts.get(rec["state"], 0) + 1
        last_search_ids[:] = [rec["id"] for rec in records]
        return {"count": len(records), "by_state": counts, "resources": records}


@beta_tool
def search_resources(
    service_category: str = "all", city: str = "", insurance: str = ""
) -> str:
    """Search the verified addiction-care resource network.

    Args:
        service_category: One of MOUD, OTP, residential, detox, outpatient_SUD,
            recovery_housing, peer_support, or all. MOUD covers methadone,
            buprenorphine, and naltrexone.
        city: Optional exact city filter (e.g. "San Jose"). The whole network
            is within the VA Palo Alto catchment, so leave empty for "near
            Palo Alto"-style requests.
        insurance: Optional insurance filter (e.g. "VA Community Care").
            Usually leave empty and report coverage per resource instead.
    """
    return json.dumps(run_search(service_category, city, insurance))


@beta_tool
def get_resource_evidence(resource_id: int) -> str:
    """Full evidence timeline (verification events + clinician notes) for one
    resource. Use to explain conflicts or how a fact is known.

    Args:
        resource_id: The resource's id from search_resources.
    """
    with get_session() as s:
        r = s.get(Resource, resource_id)
        if r is None:
            return json.dumps({"error": f"no resource with id {resource_id}"})
        events = s.exec(
            select(VerificationEvent)
            .where(VerificationEvent.resource_id == resource_id)
            .order_by(VerificationEvent.created_at.desc())  # type: ignore[union-attr]
        ).all()
        notes = s.exec(
            select(HumanNote).where(HumanNote.resource_id == resource_id)
        ).all()
        return json.dumps(
            {
                "resource": r.name,
                "events": [
                    {
                        "date": e.created_at.date().isoformat(),
                        "field": e.field,
                        "value": e.value,
                        "method": e.method,
                        "outcome": e.outcome,
                        "source": e.source,
                        "confidence": e.confidence,
                    }
                    for e in events
                ],
                "notes": [
                    {
                        "date": n.created_at.date().isoformat(),
                        "author_role": n.author_role,
                        "content": n.content,
                    }
                    for n in notes
                ],
            }
        )


@beta_tool
def prioritize_verification(resource_ids: list[int], reason: str) -> str:
    """Flag resources to the front of the next verification cycle. Use when
    the clinician wants overdue or conflicting information re-checked.
    Verification is NOT instant — it happens when the cycle runs.

    Args:
        resource_ids: ids of the resources to prioritize.
        reason: Short clinical reason (recorded for the ops log).
    """
    with get_session() as s:
        flagged = []
        for rid in resource_ids:
            r = s.get(Resource, rid)
            if r is not None:
                r.priority_flag = True
                s.add(r)
                flagged.append(r.name)
        s.commit()
    return json.dumps(
        {
            "prioritized": flagged,
            "reason": reason,
            "note": (
                "These will be contacted first when this week's verification "
                "cycle runs (see the Verification Ops tab)."
            ),
        }
    )


@beta_tool
def add_human_note(
    resource_id: int, content: str, author_role: str = "VA social work team"
) -> str:
    """Record clinician institutional knowledge about a resource, verbatim.

    Args:
        resource_id: The resource the note is about.
        content: The clinician's note, kept verbatim.
        author_role: Who is recording it (e.g. "VA social work team").
    """
    with get_session() as s:
        r = s.get(Resource, resource_id)
        if r is None:
            return json.dumps({"error": f"no resource with id {resource_id}"})
        s.add(HumanNote(resource_id=resource_id, author_role=author_role, content=content))
        s.commit()
        return json.dumps({"saved": True, "resource": r.name})


TOOLS = [search_resources, get_resource_evidence, prioritize_verification, add_human_note]


def get_client() -> Anthropic | None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    return Anthropic()


def chat_turn(client: Anthropic, history: list[dict], on_tool=None) -> str:
    """Run one agent turn. `history` is [{"role": "user"|"assistant",
    "content": str}, ...] ending with the new user message. `on_tool(name,
    input)` is called as tool calls happen so the UI can narrate them.
    Returns the final assistant text."""
    runner = client.beta.messages.tool_runner(
        model=MODEL,
        max_tokens=16000,
        thinking={"type": "adaptive"},
        output_config={"effort": "medium"},
        system=SYSTEM,
        tools=TOOLS,
        messages=history,
    )
    final_text: list[str] = []
    for message in runner:
        texts = [b.text for b in message.content if b.type == "text"]
        if on_tool:
            for block in message.content:
                if block.type == "tool_use":
                    on_tool(block.name, block.input)
        if texts:
            final_text = texts
    return "\n\n".join(final_text) if final_text else "(no response)"
