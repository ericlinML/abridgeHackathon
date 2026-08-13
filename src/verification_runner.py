"""Structured extraction for a future real verification adapter."""

from dataclasses import dataclass, field

from pydantic import BaseModel

MODEL = "gpt-5.6-sol"
REASONING_EFFORT = "high"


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
            reasoning={"effort": REASONING_EFFORT},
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
    """Refuse to create synthetic events while real outreach is unavailable."""
    del client, progress
    raise RuntimeError("Verification outreach is not configured")
