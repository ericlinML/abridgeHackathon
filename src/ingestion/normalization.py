"""Deterministic normalization helpers; no fuzzy entity matching."""

import re
import unicodedata
from datetime import datetime


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def normalized_key(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_value.lower()).strip()


def phone_digits(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else digits


def parse_source_date(value: str) -> datetime:
    value = clean_text(value)
    for pattern in (
        "%m/%d/%Y",
        "%m/%d/%y",
        "%Y-%m-%d",
        "%m/%d/%Y %I:%M:%S %p",
        "%Y-%m-%dT%H:%M:%S",
        "%A, %B %d, %Y",
    ):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    raise ValueError(f"Unrecognized source date: {value}")


def parse_california_address(value: str) -> tuple[str, str, str, str]:
    """Return full address, city, state, and ZIP while preserving source text."""
    full = clean_text(value)
    match = re.search(
        r"^(?P<street>.+?)[, ]+\s*(?P<city>[A-Za-z .'-]+),?\s+"
        r"(?P<state>CA|C\s*A)\s+(?P<postal>\d{5}(?:-\d{4})?)$",
        full,
        re.IGNORECASE,
    )
    if not match:
        return full, "", "CA", ""
    city = clean_text(match.group("city"))
    street = clean_text(match.group("street").rstrip(","))
    state = match.group("state").replace(" ", "").upper()
    postal = match.group("postal")
    return f"{street}, {city}, {state} {postal}", city, state, postal


def unique_sorted(values: list[str] | set[str]) -> list[str]:
    return sorted({clean_text(value) for value in values if clean_text(value)}, key=str.casefold)
