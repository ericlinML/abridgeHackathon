"""The verification cycle.

Processes due/prioritized resources through the (simulated) outreach adapter,
extracts structured fields from each transcript with OpenAI, and appends
VerificationEvents. In production this runs on a schedule — weekly for
bed/slot-volatile programs, monthly for stable ones; the demo triggers one
cycle manually, time-compressed.

If no API client is available (or a call fails), extraction falls back to the
seed ground truth the transcript encodes — the demo keeps working offline.
"""

from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel

from src import outreach, status
from src.database import fetch_pairs, get_session
from src.models import VerificationEvent

CYCLE_CAP = 6  # weekly capacity: prioritized resources first, then most overdue
PHONE_SRC = "AI phone verification (simulated)"
MODEL = "gpt-5.6-sol"


class ExtractedFields(BaseModel):
    accepting_new_patients: str
    intake_hours: str
    va_community_care: str


@dataclass
class CycleResult:
    resource_name: str
    outcome: str  # answered | no_answer
    fields: dict = field(default_factory=dict)
    extraction: str = "llm"  # llm | fallback
    transcript: str | None = None


def _extract(client, transcript: str, fallback: dict) -> tuple[dict, str]:
    if client is None:
        return fallback, "fallback"
    try:
        resp = client.responses.parse(
            model=MODEL,
            max_output_tokens=2048,
            input=[
                {
                    "role": "user",
                    "content": (
                        "Extract the operational facts from this verification "
                        "call transcript. Report values faithfully and "
                        "compactly; if a fact was not addressed, use "
                        "'unknown'.\n\n" + transcript
                    ),
                }
            ],
            text_format=ExtractedFields,
            store=False,
        )
        parsed = resp.output_parsed
        if parsed is None:
            return fallback, "fallback"
        return parsed.model_dump(), "llm"
    except Exception:
        return fallback, "fallback"


def run_cycle(client=None, progress=None) -> list[CycleResult]:
    """Run one verification cycle.

    `progress(stage, resource_name)` is called with stages:
    calling | extracting | recording | done | no_answer.
    """
    progress = progress or (lambda stage, name: None)
    now = datetime.now()
    results: list[CycleResult] = []
    with get_session() as s:
        queue = status.due_queue(fetch_pairs(s))[:CYCLE_CAP]
        for resource, _ in queue:
            progress("calling", resource.name)
            call = outreach.verify_by_phone(resource)

            if call["outcome"] != "answered":
                s.add(
                    VerificationEvent(
                        resource_id=resource.id,
                        field="contact_attempt",
                        value="No answer this cycle; will retry next cycle",
                        method="phone_simulated",
                        outcome="no_answer",
                        source=PHONE_SRC,
                        confidence="low",
                        created_at=now,
                    )
                )
                results.append(CycleResult(resource.name, "no_answer"))
                progress("no_answer", resource.name)
                continue

            progress("extracting", resource.name)
            ground_truth = (resource.sim_outreach or {}).get("fields", {})
            fields_out, how = _extract(client, call["transcript"], ground_truth)

            progress("recording", resource.name)
            for i, (fname, fvalue) in enumerate(fields_out.items()):
                s.add(
                    VerificationEvent(
                        resource_id=resource.id,
                        field=fname,
                        value=str(fvalue),
                        method="phone_simulated",
                        outcome="answered",
                        source=PHONE_SRC,
                        confidence="high",
                        transcript=call["transcript"] if i == 0 else None,
                        created_at=now,
                    )
                )
            resource.priority_flag = False
            s.add(resource)
            results.append(
                CycleResult(resource.name, "answered", fields_out, how, call["transcript"])
            )
            progress("done", resource.name)
        s.commit()
    return results
