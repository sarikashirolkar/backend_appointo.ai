from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Optional

from zoneinfo import ZoneInfo


PARIS_TZ = ZoneInfo("Europe/Paris")


class CalendarError(RuntimeError):
    pass


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime


def _parse_hhmm(t: str) -> time:
    hh, mm = t.split(":")
    return time(hour=int(hh), minute=int(mm))


def _combine_local(d: date, t: time, tz: ZoneInfo) -> datetime:
    # "fold" handling isn't needed for clinic hours, but DST days exist.
    # We rely on Python's zoneinfo offset resolution for naive->aware replace.
    return datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=tz)


def _ceil_to_30_minutes(dt: datetime) -> datetime:
    minute = dt.minute
    add = (30 - (minute % 30)) % 30
    if add == 0 and dt.second == 0 and dt.microsecond == 0:
        return dt.replace(second=0, microsecond=0)
    base = dt.replace(second=0, microsecond=0) + timedelta(minutes=add)
    if base.minute % 30 != 0:
        base += timedelta(minutes=(30 - base.minute % 30))
    return base


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def _clinic_open_window(d: date) -> tuple[datetime, datetime]:
    open_start = _combine_local(d, time(8, 0), PARIS_TZ)
    open_end = _combine_local(d, time(18, 0), PARIS_TZ)
    return open_start, open_end


def _is_valid_slot(patient_type: str, slot: Slot) -> bool:
    open_start, open_end = _clinic_open_window(slot.start.date())
    if slot.start < open_start or slot.end > open_end:
        return False

    if patient_type == "existing":
        return True

    # New patients: 30 min only, within 09:00–11:30 and 15:00–18:00 (inclusive end).
    if (slot.end - slot.start) != timedelta(minutes=30):
        return False

    d = slot.start.date()
    w1s = _combine_local(d, time(9, 0), PARIS_TZ)
    w1e = _combine_local(d, time(11, 30), PARIS_TZ)
    w2s = _combine_local(d, time(15, 0), PARIS_TZ)
    w2e = _combine_local(d, time(18, 0), PARIS_TZ)

    return (slot.start >= w1s and slot.end <= w1e) or (slot.start >= w2s and slot.end <= w2e)


class CalendarClient:
    def __init__(
        self,
        calendar_id: str,
        token_path: str = "token.json",
        credentials_path: str = "credentials.json",
    ) -> None:
        self.calendar_id = calendar_id
        self.token_path = token_path
        self.credentials_path = credentials_path
        self._service = None

    def _get_service(self):
        if self._service is not None:
            return self._service

        try:
            from googleapiclient.discovery import build
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from google.auth.transport.requests import Request
        except Exception as e:  # pragma: no cover
            raise CalendarError(f"Google dependencies not installed: {e}") from e

        import os

        scopes = ["https://www.googleapis.com/auth/calendar"]
        creds: Optional[Credentials] = None

        if os.path.exists(self.token_path):
            creds = Credentials.from_authorized_user_file(self.token_path, scopes=scopes)

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        elif not creds or not creds.valid:
            if not os.path.exists(self.credentials_path):
                raise CalendarError(
                    f"Missing {self.credentials_path}. Download OAuth client credentials (Desktop) and place it in project root."
                )
            flow = InstalledAppFlow.from_client_secrets_file(self.credentials_path, scopes=scopes)
            creds = flow.run_local_server(port=0)

        # Persist token for MVP/local usage.
        with open(self.token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

        self._service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def free_busy(self, start: datetime, end: datetime) -> list[dict[str, str]]:
        service = self._get_service()
        body = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "timeZone": "Europe/Paris",
            "items": [{"id": self.calendar_id}],
        }
        try:
            resp = service.freebusy().query(body=body).execute()
            return resp.get("calendars", {}).get(self.calendar_id, {}).get("busy", []) or []
        except Exception as e:
            raise CalendarError(f"freeBusy.query failed: {e}") from e

    def is_free(self, start: datetime, end: datetime) -> bool:
        busy = self.free_busy(start, end)
        for b in busy:
            b_start = datetime.fromisoformat(b["start"])
            b_end = datetime.fromisoformat(b["end"])
            if _overlaps(start, end, b_start, b_end):
                return False
        return True

    def suggest_slots_same_day(
        self,
        patient_type: str,
        d: date,
        start_hint: datetime,
        duration_minutes: int,
        max_suggestions: int = 3,
    ) -> list[str]:
        """
        Returns up to N suggested slot start times as "HH:MM" for the same date.
        Suggestions are always 30-minute increments (per requirements), even if
        the requested duration differs.
        """
        suggestions: list[str] = []

        now = datetime.now(tz=PARIS_TZ)
        open_start, open_end = _clinic_open_window(d)
        cursor = max(start_hint, open_start)
        # Also ensure we never suggest slots in the past
        if d == now.date():
            cursor = max(cursor, now)
        cursor = _ceil_to_30_minutes(cursor)

        # Suggest 30-min blocks, as requested.
        duration = timedelta(minutes=30)

        while cursor.date() == d and cursor + duration <= open_end and len(suggestions) < max_suggestions:
            slot = Slot(start=cursor, end=cursor + duration)
            if _is_valid_slot(patient_type, slot) and self.is_free(slot.start, slot.end):
                suggestions.append(cursor.strftime("%H:%M"))
            cursor += timedelta(minutes=30)

        return suggestions

    def build_slot(self, patient_type: str, d: date, hhmm: str, duration_minutes: int) -> Slot:
        start_t = _parse_hhmm(hhmm)
        start = _combine_local(d, start_t, PARIS_TZ)

        # Enforce new patient duration to 30 minutes.
        duration = 30 if patient_type == "new" else duration_minutes
        end = start + timedelta(minutes=duration)
        return Slot(start=start, end=end)

    def validate_slot_or_raise(self, patient_type: str, slot: Slot) -> None:
        if slot.end <= slot.start:
            raise CalendarError("Invalid duration")

        now = datetime.now(tz=PARIS_TZ)
        if slot.start < now - timedelta(minutes=1):
            raise CalendarError("Requested time is in the past")

        if not _is_valid_slot(patient_type, slot):
            raise CalendarError("Requested time is outside clinic rules")

    def create_appointment(
        self,
        patient_name: str,
        phone: str,
        patient_type: str,
        slot: Slot,
    ) -> dict[str, Any]:
        service = self._get_service()

        event = {
            "summary": f"Appointment - {patient_name}",
            "description": "\n".join(
                [
                    f"Patient: {patient_name}",
                    f"Phone: {phone}",
                    f"Type: {patient_type}",
                ]
            ),
            "start": {"dateTime": slot.start.isoformat(), "timeZone": "Europe/Paris"},
            "end": {"dateTime": slot.end.isoformat(), "timeZone": "Europe/Paris"},
            "extendedProperties": {
                "private": {
                    "patient_name": patient_name,
                    "phone": phone,
                    "patient_type": patient_type,
                }
            },
        }

        try:
            created = service.events().insert(calendarId=self.calendar_id, body=event).execute()
            return created
        except Exception as e:
            raise CalendarError(f"events.insert failed: {e}") from e

    def _find_event_by_extended_properties(
        self,
        patient_name: str,
        phone: str,
        time_min: datetime,
        time_max: datetime,
    ) -> Optional[dict[str, Any]]:
        service = self._get_service()
        try:
            resp = (
                service.events()
                .list(
                    calendarId=self.calendar_id,
                    timeMin=time_min.isoformat(),
                    timeMax=time_max.isoformat(),
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=10,
                    privateExtendedProperty=[f"phone={phone}", f"patient_name={patient_name}"],
                )
                .execute()
            )
            items = resp.get("items", []) or []
            return items[0] if items else None
        except Exception:
            return None

    def _find_event_by_text_scan(
        self,
        patient_name: str,
        phone: str,
        time_min: datetime,
        time_max: datetime,
    ) -> Optional[dict[str, Any]]:
        service = self._get_service()
        q = phone
        try:
            resp = (
                service.events()
                .list(
                    calendarId=self.calendar_id,
                    timeMin=time_min.isoformat(),
                    timeMax=time_max.isoformat(),
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=50,
                    q=q,
                )
                .execute()
            )
            for ev in resp.get("items", []) or []:
                desc = (ev.get("description") or "").lower()
                if phone.lower() in desc and patient_name.lower() in desc:
                    return ev
            return None
        except Exception:
            return None

    def find_existing_event(self, patient_name: str, phone: str) -> Optional[dict[str, Any]]:
        now = datetime.now(tz=PARIS_TZ)
        time_min = now - timedelta(days=30)
        time_max = now + timedelta(days=365)
        ev = self._find_event_by_extended_properties(patient_name, phone, time_min, time_max)
        if ev:
            return ev
        return self._find_event_by_text_scan(patient_name, phone, time_min, time_max)

    def reschedule_event(self, event_id: str, new_slot: Slot) -> dict[str, Any]:
        service = self._get_service()
        patch = {
            "start": {"dateTime": new_slot.start.isoformat(), "timeZone": "Europe/Paris"},
            "end": {"dateTime": new_slot.end.isoformat(), "timeZone": "Europe/Paris"},
        }
        try:
            updated = service.events().patch(calendarId=self.calendar_id, eventId=event_id, body=patch).execute()
            return updated
        except Exception as e:
            raise CalendarError(f"events.patch failed: {e}") from e

