import os
import sys
from datetime import date, timedelta

import requests


def main() -> int:
    base_url = os.getenv("BASE_URL", "http://127.0.0.1:8000")
    url = f"{base_url}/check-availability"

    # This endpoint is signature-protected. For local testing you can:
    # 1) temporarily comment out signature dependency in app.py, OR
    # 2) send a valid Retell signature (recommended when testing with Retell).
    #
    # This script focuses on payload shape and response parsing.
    signature = os.getenv("X_RETELL_SIGNATURE")
    headers = {"content-type": "application/json"}
    if signature:
        headers["x-retell-signature"] = signature

    tomorrow = date.today() + timedelta(days=1)
    payload = {
        "patient_name": "Test Patient",
        "phone": "+33123456789",
        "patient_type": "new",
        "date": tomorrow.isoformat(),
        "time": "09:00",
        "duration": 30,
    }

    r = requests.post(url, json=payload, headers=headers, timeout=20)
    print("status:", r.status_code)
    print(r.text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

