# Retell AI x Google Calendar Booking Backend (FastAPI)

Production-ready MVP backend that exposes Retell Custom Function endpoints to:

- check availability via Google Calendar `freeBusy.query`
- create appointments via `events.insert`
- reschedule appointments via `events.patch`

Timezone: `Europe/Paris`

Clinic rules enforced:

- Open hours: 08:00–18:00
- New patients: fixed 30 minutes; only 09:00–11:30 and 15:00–18:00
- Existing patients: any slot within open hours

If a requested slot is invalid or busy, the API returns up to 3 `suggested_slots` (30-min increments) for the same day.

## Files

- `app.py`: FastAPI server + endpoints + error handling + logging
- `calendar_client.py`: Google Calendar client + clinic-hours logic + slot suggestions
- `retell_security.py`: Retell signature verification (`x-retell-signature`)
- `models.py`: Pydantic request/response models
- `test_check_availability.py`: small local test script
- `requirements.txt`, `.env.example`

## Setup

### 1) Create venv and install deps

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2) Configure environment variables

```bash
cp .env.example .env
```

Set:

- `RETELL_API_KEY`: your Retell API key (used to verify `x-retell-signature`)
- `GOOGLE_CALENDAR_ID`: calendar id to write to (use `primary` or the calendar's id)

### 3) Google OAuth credentials (local MVP)

This project uses OAuth2 with a local `token.json` for MVP.

1. In Google Cloud Console:
   - Enable **Google Calendar API**
   - Create an OAuth client ID of type **Desktop app**
2. Download the OAuth client JSON and save it as:
   - `credentials.json` in the project root

On first calendar access, a browser window will open for authorization and a `token.json` will be created locally.

## Run locally

```bash
source .venv/bin/activate
uvicorn app:app --host 0.0.0.0 --port 8000
```

Health check:

```bash
curl http://127.0.0.1:8000/health
```

## Expose via ngrok

Ngrok now requires an account + authtoken. Once you have it:

```bash
ngrok config add-authtoken YOUR_NGROK_AUTHTOKEN
```

```bash
ngrok http 8000
```

Use the ngrok HTTPS URL as the base for your Retell Custom Function endpoints:

- `POST {BASE_URL}/check-availability`
- `POST {BASE_URL}/create-appointment`
- `POST {BASE_URL}/reschedule-appointment`

## Retell signature verification

The 3 Retell endpoints require the header:

- `x-retell-signature`

Verification uses the official `retell-sdk` helper (`retell.lib.verify`) when installed, and falls back to an equivalent implementation if needed.

If you call endpoints manually (curl/Postman), you must provide a valid signature header or you will receive `401`.

## Example request payloads

`/check-availability` and `/create-appointment`:

```json
{
  "patient_name": "Jane Doe",
  "phone": "+33123456789",
  "patient_type": "new",
  "date": "2026-02-10",
  "time": "09:00",
  "duration": 30
}
```

`/reschedule-appointment`:

```json
{
  "patient_name": "Jane Doe",
  "phone": "+33123456789",
  "patient_type": "existing",
  "original_date": "2026-02-10",
  "original_time": "10:00",
  "new_date": "2026-02-11",
  "new_time": "11:00",
  "duration": 30
}
```

## Local test script

```bash
python test_check_availability.py
```

Note: the endpoint is signature-protected; for true end-to-end testing you must supply a valid `X_RETELL_SIGNATURE` or test through Retell.
