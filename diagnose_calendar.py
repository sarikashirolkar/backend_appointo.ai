"""
Diagnostic script — run locally to see exactly why check-availability
returns 'no slot available' even when the Google Calendar slot is free.
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, time, timedelta
from dotenv import load_dotenv

load_dotenv()

# ── project imports ──────────────────────────────────────────────
from calendar_client import CalendarClient, CalendarError, Slot, PARIS_TZ
from calendar_client import _is_valid_slot, _clinic_open_window, _combine_local

calendar_id = os.getenv("GOOGLE_CALENDAR_ID", "primary")
print(f"GOOGLE_CALENDAR_ID = {calendar_id!r}\n")

cal = CalendarClient(calendar_id=calendar_id)

# ── basic connectivity test ──────────────────────────────────────
now = datetime.now(tz=PARIS_TZ)
print(f"Current time (Europe/Paris): {now.isoformat()}")
print(f"Current date: {now.date()}")
print(f"Current weekday: {now.strftime('%A')}\n")

# ── test for today and tomorrow ──────────────────────────────────
for label, d in [("TODAY", now.date()), ("TOMORROW", now.date() + timedelta(days=1))]:
    print(f"{'='*60}")
    print(f"  {label}  —  {d.isoformat()}  ({d.strftime('%A')})")
    print(f"{'='*60}")

    open_start, open_end = _clinic_open_window(d)
    print(f"  Clinic open window: {open_start.strftime('%H:%M')} – {open_end.strftime('%H:%M')}")

    # Check freeBusy for the whole day
    try:
        busy = cal.free_busy(open_start, open_end)
        print(f"  Google freeBusy busy blocks: {len(busy)}")
        for b in busy:
            print(f"    busy: {b['start']}  →  {b['end']}")
    except CalendarError as e:
        print(f"  ⚠ freeBusy FAILED: {e}")
        busy = []

    # Test a few sample slots for each patient type
    test_times = ["09:00", "09:30", "10:00", "10:30", "11:00", "14:00", "15:00", "16:00"]
    for pt in ("new", "existing"):
        print(f"\n  Patient type: {pt}")
        for hhmm in test_times:
            slot = cal.build_slot(pt, d, hhmm, 30)
            valid = _is_valid_slot(pt, slot)

            # Check if in the past
            in_past = slot.start < (now - timedelta(minutes=1))

            # Check freeBusy
            if valid and not in_past:
                try:
                    free = cal.is_free(slot.start, slot.end)
                except CalendarError:
                    free = "ERROR"
            else:
                free = "skipped"

            status = ""
            if in_past:
                status = "⏰ IN PAST"
            elif not valid:
                status = "❌ CLINIC RULES"
            elif free == "ERROR":
                status = "⚠ FREEBUSY ERROR"
            elif free:
                status = "✅ AVAILABLE"
            else:
                status = "🔴 BUSY on calendar"

            print(f"    {hhmm}  [{slot.start.isoformat()} → {slot.end.isoformat()}]  valid={valid}  free={free}  → {status}")

    print()

# ── test what Retell would actually send ─────────────────────────
print("="*60)
print("  SIMULATING RETELL CALL for /check-availability")
print("="*60)

# Simulate what Retell typically sends
tomorrow = now.date() + timedelta(days=1)
for pt in ("new", "existing"):
    for hhmm in ("09:00", "10:00", "15:00"):
        print(f"\n  → patient_type={pt}  date={tomorrow}  time={hhmm}  duration=30")
        slot = cal.build_slot(pt, tomorrow, hhmm, 30)
        print(f"    Built slot: {slot.start.isoformat()} → {slot.end.isoformat()}")

        try:
            cal.validate_slot_or_raise(pt, slot)
            print(f"    validate_slot_or_raise: ✅ PASSED")
        except CalendarError as e:
            print(f"    validate_slot_or_raise: ❌ FAILED — {e}")
            continue

        try:
            free = cal.is_free(slot.start, slot.end)
            print(f"    is_free: {free}")
            if free:
                print(f"    RESULT: ✅ Would return available=True")
            else:
                print(f"    RESULT: 🔴 Would return available=False (busy)")
        except CalendarError as e:
            print(f"    is_free: ⚠ ERROR — {e}")

print("\nDone.")
