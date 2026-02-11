from __future__ import annotations

import hmac
import hashlib
import re
import time
from typing import Optional


_SIG_RE = re.compile(r"v=(\d+),d=(.*)")
_FIVE_MINUTES_MS = 5 * 60 * 1000


def _fallback_verify(body_str: str, api_key: str, signature: str) -> bool:
    """
    Retell signature format (per retell-sdk implementation):
      signature = "v=<timestamp_ms>,d=<hmac_sha256_hexdigest(body + timestamp_ms)>"
    The HMAC is computed as: HMAC-SHA256(key=api_key, msg=body_str + str(timestamp_ms))
    with a 5 minute tolerance.
    """
    m = _SIG_RE.search(signature or "")
    if not m:
        return False

    poststamp_ms = int(m.group(1))
    post_digest = m.group(2)

    now_ms = int(time.time() * 1000)
    if abs(now_ms - poststamp_ms) > _FIVE_MINUTES_MS:
        return False

    # Exactly matches SDK: hmac.new(secret.encode(), ...).update((input_str + str(timestamp)).encode())
    h = hmac.new(api_key.encode(), digestmod=hashlib.sha256)
    h.update(f"{body_str}{poststamp_ms}".encode())
    digest = h.hexdigest()
    return hmac.compare_digest(digest, post_digest)


def verify_retell_signature(body: bytes, signature: Optional[str], api_key: str) -> bool:
    """
    Verifies the Retell request signature using the official retell-sdk helper if present.
    Falls back to an equivalent implementation if the SDK isn't installed.
    """
    if not signature or not api_key:
        return False

    try:
        body_str = body.decode("utf-8")
    except UnicodeDecodeError:
        return False

    try:
        # retell-sdk exposes this helper at retell.lib.verify
        from retell.lib import verify as sdk_verify  # type: ignore

        result = bool(sdk_verify(body_str, api_key, signature))
        if not result:
            # Debug: also try fallback to compare
            fb = _fallback_verify(body_str, api_key, signature)
            import sys
            print(f"[SIG_DEBUG] SDK verify={result}, fallback={fb}, sig={signature[:40]}, key={api_key[:10]}, body_len={len(body_str)}", file=sys.stderr)
        return result
    except Exception as e:
        import sys
        print(f"[SIG_DEBUG] SDK exception: {e}", file=sys.stderr)
        # If anything is off (missing sdk, import error, etc.), use fallback.
        return _fallback_verify(body_str, api_key, signature)

