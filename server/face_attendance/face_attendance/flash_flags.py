"""Pure server-side flash kill-switch helpers (no Frappe import)."""

from __future__ import annotations

import json

FLASH_MODES = ("Off", "Shadow", "On")


def effective_flash_mode(global_enabled, device_mode):
    """Global off always forces Off; unknown device values are Off."""
    if not global_enabled:
        return "Off"
    mode = str(device_mode or "Off").strip()
    for candidate in FLASH_MODES:
        if candidate.lower() == mode.lower():
            return candidate
    return "Off"


def parse_flash_config(value):
    """Parse the optional JSON settings value; malformed input becomes an empty map."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def sync_flash_payload(global_enabled, device_mode, flash_config_value=None):
    mode = effective_flash_mode(global_enabled, device_mode)
    if mode == "Off":
        return {}
    return {"flash_mode": mode, "flash_config": parse_flash_config(flash_config_value)}
