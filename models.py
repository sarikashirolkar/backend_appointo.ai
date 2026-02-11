from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


PatientType = Literal["new", "existing"]


# ── Flexible date parsing ──────────────────────────────────

_MONTH_MAP = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}


def _parse_flexible_date(v: str) -> date:
    """Parse many date formats an LLM might generate."""
    v = v.strip()

    # ISO: 2026-02-11 or 2026-02-11T...
    try:
        return date.fromisoformat(v[:10])
    except (ValueError, IndexError):
        pass

    # "February 11, 2026" / "Feb 11 2026" / "11 February 2026"
    m = re.match(
        r"(?P<a>\w+)\s+(?P<b>\d{1,2}),?\s+(?P<c>\d{4})", v, re.IGNORECASE
    )
    if m:
        month = _MONTH_MAP.get(m.group("a").lower())
        if month:
            return date(int(m.group("c")), month, int(m.group("b")))

    m = re.match(
        r"(?P<day>\d{1,2})\s+(?P<month>\w+),?\s+(?P<year>\d{4})", v, re.IGNORECASE
    )
    if m:
        month = _MONTH_MAP.get(m.group("month").lower())
        if month:
            return date(int(m.group("year")), month, int(m.group("day")))

    # DD/MM/YYYY or DD-MM-YYYY  (European convention)
    m = re.match(r"(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", v)
    if m:
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # Heuristic: if first number > 12, it must be the day (DD/MM/YYYY)
        if a > 12:
            return date(year, b, a)
        # If second > 12, it must be the day (MM/DD/YYYY)
        if b > 12:
            return date(year, a, b)
        # Ambiguous — assume DD/MM/YYYY (European, matching Europe/Paris tz)
        return date(year, b, a)

    # MM/DD/YYYY where both are ≤ 12 already handled above

    raise ValueError(
        f"Cannot parse date: {v!r}. Use YYYY-MM-DD or a recognisable format."
    )


# ── Flexible time parsing ──────────────────────────────────

def _parse_flexible_time(v: str) -> str:
    """Normalise various time formats to HH:MM (24h)."""
    v = v.strip().lower()

    # "10:30" / "09:00"
    m = re.match(r"^(\d{1,2}):(\d{2})$", v)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"

    # "10:30 AM" / "2:00 pm" / "10:30am"
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(am|pm)$", v)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if m.group(3) == "pm" and h != 12:
            h += 12
        elif m.group(3) == "am" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"

    # "10 AM" / "2 pm" / "10am"
    m = re.match(r"^(\d{1,2})\s*(am|pm)$", v)
    if m:
        h = int(m.group(1))
        if m.group(2) == "pm" and h != 12:
            h += 12
        elif m.group(2) == "am" and h == 12:
            h = 0
        if 0 <= h <= 23:
            return f"{h:02d}:00"

    # "10" / "9" (bare hour)
    m = re.match(r"^(\d{1,2})$", v)
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return f"{h:02d}:00"

    # "1000" / "0930" (military)
    m = re.match(r"^(\d{2})(\d{2})$", v)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"

    raise ValueError(
        f"Cannot parse time: {v!r}. Use HH:MM (24h) or a recognisable format."
    )


class CheckAvailabilityRequest(BaseModel):
    patient_name: str = Field(..., min_length=1, max_length=200)
    phone: str = Field(..., min_length=3, max_length=50)
    patient_type: PatientType
    date: date
    time: str = Field(..., description="HH:MM (24h)")
    duration: int = Field(..., ge=5, le=240, description="minutes")

    @field_validator("date", mode="before")
    @classmethod
    def validate_date(cls, v):
        if isinstance(v, date) and not isinstance(v, datetime):
            return v
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, str):
            return _parse_flexible_date(v)
        raise ValueError(f"Cannot interpret date: {v!r}")

    @field_validator("time", mode="before")
    @classmethod
    def validate_time(cls, v: str) -> str:
        if not isinstance(v, str):
            v = str(v)
        return _parse_flexible_time(v)


class CheckAvailabilityResponse(BaseModel):
    available: bool
    suggested_slots: list[str]


class CreateAppointmentRequest(CheckAvailabilityRequest):
    # Same payload as check-availability for MVP.
    pass


class CreateAppointmentResponse(BaseModel):
    status: Literal["confirmed"]
    event_id: str
    start: str
    end: str


class RescheduleAppointmentRequest(BaseModel):
    patient_name: str = Field(..., min_length=1, max_length=200)
    phone: str = Field(..., min_length=3, max_length=50)
    patient_type: PatientType
    original_date: date
    original_time: str = Field(..., description="HH:MM (24h)")
    new_date: date
    new_time: str = Field(..., description="HH:MM (24h)")
    duration: int = Field(..., ge=5, le=240, description="minutes")
    # Optional fast path if you already store it on the Retell side.
    event_id: Optional[str] = None

    @field_validator("original_date", "new_date", mode="before")
    @classmethod
    def validate_date(cls, v):
        if isinstance(v, date) and not isinstance(v, datetime):
            return v
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, str):
            return _parse_flexible_date(v)
        raise ValueError(f"Cannot interpret date: {v!r}")

    @field_validator("original_time", "new_time", mode="before")
    @classmethod
    def validate_time(cls, v: str) -> str:
        if not isinstance(v, str):
            v = str(v)
        return _parse_flexible_time(v)


class RescheduleAppointmentResponse(BaseModel):
    status: Literal["rescheduled"]
    event_id: str
    start: str
    end: str

