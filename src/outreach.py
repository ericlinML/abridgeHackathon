"""Outreach adapter seam.

Real-source mode intentionally ships without automated phone or email access.
"""

from src.models import Resource

OUTREACH_CONFIGURED = False


class OutreachNotConfigured(RuntimeError):
    pass


def verify_by_phone(resource: Resource) -> dict:
    """Verify by phone once a real adapter is configured."""
    raise OutreachNotConfigured(f"Phone outreach is not configured for {resource.name}")


def verify_by_email(resource: Resource) -> dict:
    """Verify by email once a real adapter is configured."""
    raise OutreachNotConfigured(f"Email outreach is not configured for {resource.name}")
