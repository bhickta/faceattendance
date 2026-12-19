"""Pure cursor, window and limit+1 paging helpers (no Frappe import)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import date, datetime

MAXIMUM_WINDOW_DAYS = 92
DEFAULT_CURSOR_TTL_SECONDS = 7 * 24 * 60 * 60


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def encode_cursor(payload, secret, expires_at=None):
    """Encode an opaque HMAC-signed cursor from a JSON-serialisable payload."""
    if expires_at is not None:
        if isinstance(expires_at, datetime):
            expires_at = int(expires_at.timestamp())
        payload = {**payload, "exp": int(expires_at)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(str(secret).encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return _b64encode(raw) + "." + signature


def decode_cursor(cursor, secret, now=None):
    """Return the cursor payload or raise ValueError for bad, tampered or expired cursors."""
    if not cursor or "." not in str(cursor):
        raise ValueError("Invalid cursor")
    encoded, signature = str(cursor).split(".", 1)
    try:
        raw = _b64decode(encoded)
    except Exception as error:
        raise ValueError("Invalid cursor") from error
    expected = hmac.new(str(secret).encode("utf-8"), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise ValueError("Invalid cursor")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (TypeError, ValueError) as error:
        raise ValueError("Invalid cursor") from error
    if not isinstance(payload, dict):
        raise ValueError("Invalid cursor")
    expires = payload.get("exp")
    if expires is not None:
        if isinstance(now, datetime):
            now_value = now.timestamp()
        elif now is None:
            import time

            now_value = time.time()
        else:
            now_value = float(now)
        if now_value > float(expires):
            raise ValueError("Cursor has expired")
    return payload


def validate_window(start, end, max_days=MAXIMUM_WINDOW_DAYS):
    """Validate a [start, end) window and return (start_date, end_date, days)."""
    start_date = start if isinstance(start, date) else date.fromisoformat(str(start))
    end_date = end if isinstance(end, date) else date.fromisoformat(str(end))
    if end_date < start_date:
        raise ValueError("to_date must be on or after from_date")
    days = (end_date - start_date).days + 1
    if days > max_days:
        raise ValueError(f"Date window is {days} days; maximum is {max_days} days")
    return start_date, end_date, days


def limit_plus_one(rows, size):
    """Return (page_rows, has_more) from a query fetched with limit+1."""
    size = max(1, int(size))
    if len(rows) > size:
        return rows[:size], True
    return rows[:size], False
