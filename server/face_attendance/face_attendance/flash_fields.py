"""Pure sanitiser for optional flash/batch evidence fields (no Frappe import)."""

from __future__ import annotations

import uuid

CAPTURE_MODES = {"LEGACY", "FLASH"}
DIRECTION_SOURCES = {"GATE", "TOGGLE", "BUTTON"}
SHADOW_DECISIONS = {"SAME", "DIFFERENT", "UNDECIDED", "ESCALATED"}
FLASH_FIELD_NAMES = (
    "capture_mode",
    "capture_group_id",
    "group_size",
    "track_age_ms",
    "frames_used",
    "escalated",
    "direction_source",
    "shadow_decision",
)


def _integer(value, minimum, maximum):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        parsed = int(value)
    elif isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError:
            return None
    else:
        return None
    if minimum <= parsed <= maximum:
        return parsed
    return None


def _uuid(value):
    if value is None:
        return None
    text = str(value).strip()
    try:
        if str(uuid.UUID(text)) != text.lower():
            return None
    except (TypeError, ValueError):
        return None
    return text.lower()


def sanitize_flash_fields(event):
    """Return the seven optional fields; invalid values become None (stored empty)."""
    if not isinstance(event, dict):
        event = {}
    capture_mode = event.get("capture_mode")
    if isinstance(capture_mode, str) and capture_mode.strip().upper() in CAPTURE_MODES:
        capture_mode = capture_mode.strip().upper()
    else:
        capture_mode = None
    direction_source = event.get("direction_source")
    if isinstance(direction_source, str) and direction_source.strip().upper() in DIRECTION_SOURCES:
        direction_source = direction_source.strip().upper()
    else:
        direction_source = None
    escalated = event.get("escalated")
    if not isinstance(escalated, bool):
        escalated = None
    shadow_decision = event.get("shadow_decision")
    if isinstance(shadow_decision, str) and shadow_decision.strip().upper() in SHADOW_DECISIONS:
        shadow_decision = shadow_decision.strip().upper()
    else:
        shadow_decision = None
    return {
        "capture_mode": capture_mode,
        "capture_group_id": _uuid(event.get("capture_group_id")),
        "group_size": _integer(event.get("group_size"), 1, 8),
        "track_age_ms": _integer(event.get("track_age_ms"), 0, 60_000),
        "frames_used": _integer(event.get("frames_used"), 1, 20),
        "escalated": escalated,
        "direction_source": direction_source,
        "shadow_decision": shadow_decision,
    }
