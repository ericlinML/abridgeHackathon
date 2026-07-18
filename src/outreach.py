"""Outreach adapter.

For the hackathon this returns canned transcripts from per-resource seed
ground truth — deterministic, so rehearsal and show behave identically. The
interface is exactly what a production integration (Twilio voice agent, email
sequencing) would implement behind the same two functions.
"""

from src.models import Resource


def verify_by_phone(resource: Resource) -> dict:
    """Simulate a verification phone call.

    Returns {"outcome": "answered" | "no_answer", "transcript": str | None}.
    """
    sim = resource.sim_outreach or {}
    if sim.get("outcome", "no_answer") != "answered":
        return {"outcome": "no_answer", "transcript": None}
    return {"outcome": "answered", "transcript": sim.get("transcript", "")}


def verify_by_email(resource: Resource) -> dict:
    """Same shape as verify_by_phone; kept to make the adapter seam explicit."""
    return verify_by_phone(resource)
