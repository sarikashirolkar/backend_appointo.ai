from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
import structlog

from calendar_client import CalendarClient, CalendarError, PARIS_TZ
from models import (
    CheckAvailabilityRequest,
    CheckAvailabilityResponse,
    CreateAppointmentRequest,
    CreateAppointmentResponse,
    RescheduleAppointmentRequest,
    RescheduleAppointmentResponse,
)
from retell_security import verify_retell_signature


load_dotenv()


def _configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.WriteLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )


_configure_logging()
log = structlog.get_logger()


def _get_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return v


_CALENDAR_CLIENT: CalendarClient | None = None


def _calendar() -> CalendarClient:
    global _CALENDAR_CLIENT
    if _CALENDAR_CLIENT is None:
        calendar_id = _get_env("GOOGLE_CALENDAR_ID")
        _CALENDAR_CLIENT = CalendarClient(calendar_id=calendar_id)
    return _CALENDAR_CLIENT


def _extract_args(body: bytes) -> dict[str, Any]:
    """
    Retell sends:  { "call": {...}, "name": "func_name", "args": { ...params } }
    Extract and return the inner "args" dict.  If the body is already a flat
    dict (direct call / testing), return it as-is.
    """
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {}
    if isinstance(data, dict) and "args" in data:
        return data["args"] or {}
    return data


async def require_retell_signature(
    request: Request,
    x_retell_signature: str | None = Header(default=None),
) -> bytes:
    api_key = os.getenv("RETELL_API_KEY", "")
    body = await request.body()

    # If SKIP_SIGNATURE_CHECK is set, allow all requests (for local testing only).
    if os.getenv("SKIP_SIGNATURE_CHECK", "").lower() in ("1", "true", "yes"):
        log.warning("signature_check_skipped")
        return body

    log.info(
        "signature_check",
        has_signature=bool(x_retell_signature),
        body_len=len(body),
    )
    if not verify_retell_signature(body=body, signature=x_retell_signature, api_key=api_key):
        raise HTTPException(status_code=401, detail="Invalid Retell signature")
    return body


app = FastAPI(title="Retell x Google Calendar Booking API", version="1.0.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(CalendarError)
def calendar_error_handler(_: Request, exc: CalendarError) -> JSONResponse:
    log.error("calendar_error", error=str(exc))
    return JSONResponse(status_code=500, content={"error": "calendar_error", "message": str(exc)})


@app.exception_handler(Exception)
def unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", error=str(exc), exc_info=True)
    return JSONResponse(status_code=500, content={"error": "internal_error"})


def _slot_suggestions(cal: CalendarClient, patient_type: str, req_date, hint_dt, duration_minutes: int) -> list[str]:
    try:
        return cal.suggest_slots_same_day(
            patient_type=patient_type,
            d=req_date,
            start_hint=hint_dt,
            duration_minutes=duration_minutes,
            max_suggestions=3,
        )
    except Exception:
        return []


@app.post("/check-availability")
def check_availability(
    request: Request,
    body: bytes = Depends(require_retell_signature),
) -> Any:
    args = _extract_args(body)
    log.info("check_availability_args", args=args)
    try:
        payload = CheckAvailabilityRequest(**args)
    except Exception as e:
        log.error("check_availability_parse_error", error=str(e), args=args)
        raise HTTPException(status_code=400, detail={"message": f"Invalid input: {e}"})

    cal = _calendar()

    slot = cal.build_slot(payload.patient_type, payload.date, payload.time, payload.duration)
    log.info(
        "check_availability_slot_built",
        patient_type=payload.patient_type,
        date=str(payload.date),
        time=payload.time,
        duration=payload.duration,
        slot_start=slot.start.isoformat(),
        slot_end=slot.end.isoformat(),
    )
    try:
        cal.validate_slot_or_raise(payload.patient_type, slot)
    except CalendarError as e:
        log.warning(
            "check_availability_validation_failed",
            reason=str(e),
            patient_type=payload.patient_type,
            slot_start=slot.start.isoformat(),
            slot_end=slot.end.isoformat(),
        )
        suggested = _slot_suggestions(cal, payload.patient_type, payload.date, slot.start, payload.duration)
        return CheckAvailabilityResponse(available=False, suggested_slots=suggested)

    free = cal.is_free(slot.start, slot.end)
    log.info(
        "check_availability_freebusy_result",
        is_free=free,
        slot_start=slot.start.isoformat(),
        slot_end=slot.end.isoformat(),
        calendar_id=cal.calendar_id,
    )
    if free:
        return CheckAvailabilityResponse(available=True, suggested_slots=[])

    suggested = _slot_suggestions(cal, payload.patient_type, payload.date, slot.start, payload.duration)
    return CheckAvailabilityResponse(available=False, suggested_slots=suggested)


@app.post("/create-appointment")
def create_appointment(
    request: Request,
    body: bytes = Depends(require_retell_signature),
) -> Any:
    args = _extract_args(body)
    try:
        payload = CreateAppointmentRequest(**args)
    except Exception as e:
        raise HTTPException(status_code=400, detail={"message": f"Invalid input: {e}"})

    cal = _calendar()
    slot = cal.build_slot(payload.patient_type, payload.date, payload.time, payload.duration)

    try:
        cal.validate_slot_or_raise(payload.patient_type, slot)
    except CalendarError as e:
        suggested = _slot_suggestions(cal, payload.patient_type, payload.date, slot.start, payload.duration)
        raise HTTPException(status_code=400, detail={"message": str(e), "suggested_slots": suggested})

    if not cal.is_free(slot.start, slot.end):
        suggested = _slot_suggestions(cal, payload.patient_type, payload.date, slot.start, payload.duration)
        raise HTTPException(status_code=400, detail={"message": "requested_slot_busy", "suggested_slots": suggested})

    created = cal.create_appointment(payload.patient_name, payload.phone, payload.patient_type, slot)
    ev_id = created.get("id")
    start = created.get("start", {}).get("dateTime")
    end = created.get("end", {}).get("dateTime")

    log.info(
        "appointment_created",
        event_id=ev_id,
        patient_type=payload.patient_type,
        date=str(payload.date),
        time=payload.time,
    )
    return CreateAppointmentResponse(status="confirmed", event_id=ev_id, start=start, end=end)


@app.post("/reschedule-appointment")
def reschedule_appointment(
    request: Request,
    body: bytes = Depends(require_retell_signature),
) -> Any:
    args = _extract_args(body)
    try:
        payload = RescheduleAppointmentRequest(**args)
    except Exception as e:
        raise HTTPException(status_code=400, detail={"message": f"Invalid input: {e}"})

    cal = _calendar()

    new_slot = cal.build_slot(payload.patient_type, payload.new_date, payload.new_time, payload.duration)
    try:
        cal.validate_slot_or_raise(payload.patient_type, new_slot)
    except CalendarError as e:
        suggested = _slot_suggestions(cal, payload.patient_type, payload.new_date, new_slot.start, payload.duration)
        raise HTTPException(status_code=400, detail={"message": str(e), "suggested_slots": suggested})

    if not cal.is_free(new_slot.start, new_slot.end):
        suggested = _slot_suggestions(cal, payload.patient_type, payload.new_date, new_slot.start, payload.duration)
        raise HTTPException(status_code=400, detail={"message": "requested_slot_busy", "suggested_slots": suggested})

    event: dict[str, Any] | None = None
    if payload.event_id:
        event = {"id": payload.event_id}
    else:
        event = cal.find_existing_event(payload.patient_name, payload.phone)

    if not event or not event.get("id"):
        raise HTTPException(status_code=400, detail={"message": "event_not_found"})

    updated = cal.reschedule_event(event["id"], new_slot)
    ev_id = updated.get("id")
    start = updated.get("start", {}).get("dateTime")
    end = updated.get("end", {}).get("dateTime")

    log.info(
        "appointment_rescheduled",
        event_id=ev_id,
        new_start=start,
        new_end=end,
        at=datetime.now(tz=PARIS_TZ).isoformat(),
    )
    return RescheduleAppointmentResponse(status="rescheduled", event_id=ev_id, start=start, end=end)
