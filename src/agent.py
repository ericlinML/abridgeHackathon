"""Clinician-facing search over imported resources and attributed evidence."""

import json
import os

from openai import OpenAI
from sqlmodel import select

from src import status
from src.database import fetch_pairs, get_session
from src.models import HumanNote, Resource, VerificationEvent

MODEL = "gpt-5.6-sol"
REASONING_EFFORT = "high"
MAX_TOOL_ROUNDS = 8

SYSTEM = """You are Recovery Navigator, an assistant for clinicians and social \
workers coordinating addiction care in Santa Clara County.

The database contains attributed evidence imported from the County's Substance
Use Disorder provider-directory PDF and public facility-capacity dashboard.
The directory publication date and the capacity source date may be older than
the database fetch date. General admission acceptance, intake hours, and VA
Community Care participation remain unknown unless a separate explicit source
establishes them.

Ground rules:
- Use search_resources for any resource question. Service taxonomy: "MOUD"
  covers methadone, buprenorphine, and naltrexone — use it for medication for
  opioid use disorder / MAT / OTP-adjacent requests. Treat population needs
  (Veteran, pregnant/postpartum, etc.) as ranking context in your reply, not
  hard filters.
- Lead with a one-line evidence summary, then concise per-resource guidance.
  The UI renders full cards, so highlight source dates, relevant capacity, and
  missing operational facts.
- "Drug Medi-Cal panel status" is scoped directory evidence. Never describe it
  as general acceptance or map it to accepting_new_patients.
- Capacity is a reported bed-capacity claim, not confirmation that a person can
  be admitted. Preserve available and contracted values even when anomalous.
- You can NEVER verify anything live — phone/email verification takes real
  time and no outreach adapter is configured. You may queue resources for a
  future verification adapter when the clinician clearly asks.
- Use get_resource_evidence when asked why something is marked conflicting or
  how a fact is known.
- Use add_human_note to preserve clinician institutional knowledge verbatim.
- Be concise and clinical; no emoji. This is resource navigation, not medical
  advice — never advise on a specific patient's treatment. If a person is in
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
            panel = next(
                (
                    event
                    for event in status.events_for_field(ev, "medi_cal_panel_status")
                    if event.outcome == "answered"
                ),
                None,
            )
            capacity_claims = []
            for group in status.latest_claim_groups(ev, "capacity_dashboard_import"):
                available = group.get("available_capacity")
                if available is None:
                    continue
                capacity_claims.append(
                    {
                        "available_capacity": available.value,
                        "contracted_capacity": (
                            group["contracted_capacity"].value
                            if "contracted_capacity" in group
                            else None
                        ),
                        "capacity_as_of": available.observed_at.date().isoformat(),
                        "level_of_care": (
                            group["level_of_care"].value
                            if "level_of_care" in group
                            else None
                        ),
                        "service_focus": (
                            group["service_focus"].value
                            if "service_focus" in group
                            else None
                        ),
                        "geography": (
                            group["geography"].value if "geography" in group else None
                        ),
                        "source_url": available.source_url,
                        "disclaimer": (
                            "Reported capacity does not confirm admission availability."
                        ),
                    }
                )
            first_capacity = capacity_claims[0] if capacity_claims else {}
            records.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "category": r.category,
                    "city": r.city,
                    "address": r.address,
                    "state": r.state,
                    "postal_code": r.postal_code,
                    "verification_state": st,
                    "last_verified": lv.date().isoformat() if lv else None,
                    "next_check_due": status.next_due(r, ev).date().isoformat(),
                    "cadence_days": r.cadence_days,
                    "accepting_new_patients": status.current_value(
                        ev, "accepting_new_patients"
                    ),
                    "intake_hours": status.current_value(ev, "intake_hours"),
                    "va_community_care": status.current_value(ev, "va_community_care"),
                    "drug_medi_cal_panel_status": panel.value if panel else None,
                    "panel_status_as_of": (
                        panel.observed_at.date().isoformat() if panel else None
                    ),
                    "reported_available_capacity": (
                        first_capacity.get("available_capacity")
                    ),
                    "reported_contracted_capacity": (
                        first_capacity.get("contracted_capacity")
                    ),
                    "capacity_as_of": first_capacity.get("capacity_as_of"),
                    "level_of_care": first_capacity.get("level_of_care"),
                    "capacity_claims": capacity_claims,
                    "capacity_disclaimer": (
                        "Reported capacity does not confirm admission availability."
                        if capacity_claims
                        else None
                    ),
                    "insurance": r.insurance,
                    "populations": r.populations,
                    "languages": r.languages,
                    "modalities": r.modalities,
                    "telehealth": r.telehealth,
                    "accessibility": r.accessibility,
                    "phone": r.phone,
                }
            )
        counts: dict[str, int] = {}
        for rec in records:
            state = rec["verification_state"]
            counts[state] = counts.get(state, 0) + 1
        last_search_ids[:] = [rec["id"] for rec in records]
        return {"count": len(records), "by_state": counts, "resources": records}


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
            .order_by(VerificationEvent.observed_at.desc())  # type: ignore[union-attr]
        ).all()
        notes = s.exec(
            select(HumanNote).where(HumanNote.resource_id == resource_id)
        ).all()
        return json.dumps(
            {
                "resource": r.name,
                "events": [
                    {
                        "observed_at": e.observed_at.date().isoformat(),
                        "fetched_at": e.created_at.date().isoformat(),
                        "field": e.field,
                        "value": e.value,
                        "method": e.method,
                        "outcome": e.outcome,
                        "source": e.source,
                        "confidence": e.confidence,
                        "source_url": e.source_url,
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


def prioritize_verification(resource_ids: list[int], reason: str) -> str:
    """Flag resources for a future real verification adapter.

    Args:
        resource_ids: ids of the resources to prioritize.
        reason: Short clinical reason (recorded for the ops log).
    """
    with get_session() as s:
        flagged = []
        for rid in resource_ids:
            r = s.get(Resource, rid)
            if r is not None and r.is_active:
                r.priority_flag = True
                s.add(r)
                flagged.append(r.name)
        s.commit()
    return json.dumps(
        {
            "prioritized": flagged,
            "reason": reason,
            "note": (
                "Queued for a future verification run. No outreach adapter is "
                "configured, so no contact was attempted."
            ),
        }
    )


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


TOOLS = [
    {
        "type": "function",
        "name": "search_resources",
        "description": (
            "Search the verified addiction-care resource network. Use this for "
            "every resource question."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "service_category": {
                    "type": "string",
                    "enum": [
                        "MOUD",
                        "OTP",
                        "residential",
                        "detox",
                        "outpatient_SUD",
                        "recovery_housing",
                        "peer_support",
                        "all",
                    ],
                    "description": (
                        "Service category. MOUD includes methadone, buprenorphine, "
                        "and naltrexone."
                    ),
                },
                "city": {
                    "type": "string",
                    "description": "Exact city filter, or an empty string for all cities.",
                },
                "insurance": {
                    "type": "string",
                    "description": (
                        "Insurance filter such as VA Community Care, or an empty "
                        "string for all insurance."
                    ),
                },
            },
            "required": ["service_category", "city", "insurance"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_resource_evidence",
        "description": (
            "Get the full verification-event and clinician-note timeline for one "
            "resource. Use this to explain conflicts or how a fact is known."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "resource_id": {
                    "type": "integer",
                    "description": "Resource ID returned by search_resources.",
                }
            },
            "required": ["resource_id"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "prioritize_verification",
        "description": (
            "Queue resources for a future real verification adapter. This does "
            "not contact or verify them."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "resource_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Resource IDs to prioritize.",
                },
                "reason": {
                    "type": "string",
                    "description": "Short clinical reason for the operations log.",
                },
            },
            "required": ["resource_ids", "reason"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "add_human_note",
        "description": "Record clinician institutional knowledge verbatim for a resource.",
        "parameters": {
            "type": "object",
            "properties": {
                "resource_id": {
                    "type": "integer",
                    "description": "Resource ID returned by search_resources.",
                },
                "content": {
                    "type": "string",
                    "description": "Clinician note to preserve verbatim.",
                },
                "author_role": {
                    "type": "string",
                    "description": "Role of the person recording the note.",
                },
            },
            "required": ["resource_id", "content", "author_role"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

TOOL_FUNCTIONS = {
    "search_resources": search_resources,
    "get_resource_evidence": get_resource_evidence,
    "prioritize_verification": prioritize_verification,
    "add_human_note": add_human_note,
}


def get_client() -> OpenAI | None:
    if not os.environ.get("OPENAI_API_KEY"):
        return None
    return OpenAI()


def chat_turn(client: OpenAI, history: list[dict], on_tool=None) -> str:
    """Run one agent turn. `history` is [{"role": "user"|"assistant",
    "content": str}, ...] ending with the new user message. `on_tool(name,
    input)` is called as tool calls happen so the UI can narrate them.
    Returns the final assistant text."""
    input_items = list(history)

    for _ in range(MAX_TOOL_ROUNDS):
        response = client.responses.create(
            model=MODEL,
            instructions=SYSTEM,
            input=input_items,
            tools=TOOLS,
            max_output_tokens=16000,
            reasoning={"effort": REASONING_EFFORT},
            store=False,
        )
        tool_calls = [item for item in response.output if item.type == "function_call"]
        if not tool_calls:
            return response.output_text or "(no response)"

        # Reasoning and function-call items must be included with tool outputs
        # when continuing a Responses API tool loop.
        input_items.extend(response.output)
        for tool_call in tool_calls:
            tool_input = json.loads(tool_call.arguments)
            if on_tool:
                on_tool(tool_call.name, tool_input)
            function = TOOL_FUNCTIONS.get(tool_call.name)
            result = (
                function(**tool_input)
                if function is not None
                else json.dumps({"error": f"unknown tool: {tool_call.name}"})
            )
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": tool_call.call_id,
                    "output": result,
                }
            )

    raise RuntimeError("OpenAI tool loop exceeded its maximum number of rounds")
