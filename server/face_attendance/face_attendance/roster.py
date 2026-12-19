"""Pure roster version, delta selection and paging helpers (no Frappe import)."""

from __future__ import annotations

GLOBAL_BRANCH = "__global__"
DEFAULT_PAGE_SIZE = 500
MAXIMUM_PAGE_SIZE = 500
LOG_RETENTION_DAYS = 30


def combine_version(branch_version, global_version) -> str:
    return f"{int(branch_version or 0)}:{int(global_version or 0)}"


def parse_version(value):
    """Return (branch_version, global_version) or None for an unknown version."""
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit():
        return int(text), 0
    parts = text.split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[0]), int(parts[1])


def select_roster_mode(kiosk_version, branch_version, global_version, branch_floor, global_floor):
    """Choose unchanged, delta or full and return (mode, server_version)."""
    branch_version = int(branch_version or 0)
    global_version = int(global_version or 0)
    server_version = combine_version(branch_version, global_version)
    parsed = parse_version(kiosk_version)
    if parsed is None:
        return "full", server_version
    kiosk_branch, kiosk_global = parsed
    if kiosk_branch == branch_version and kiosk_global == global_version:
        return "unchanged", server_version
    if kiosk_branch > branch_version or kiosk_global > global_version:
        return "full", server_version
    if kiosk_branch < int(branch_floor or 0) or kiosk_global < int(global_floor or 0):
        return "full", server_version
    return "delta", server_version


def clamp_page_size(value) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError):
        size = DEFAULT_PAGE_SIZE
    return max(1, min(size, MAXIMUM_PAGE_SIZE))


def page_slice(rows, page_size):
    """Return (page_rows, next_cursor) using limit+1 rows from the caller."""
    size = clamp_page_size(page_size)
    if len(rows) > size:
        return rows[:size], rows[size - 1]["name"]
    return rows[:size], None


def roster_checksum(branch, template_names) -> str:
    import hashlib

    material = "\n".join(sorted(str(name) for name in template_names))
    return hashlib.sha256(f"{branch}\n{material}".encode()).hexdigest()


def needs_roster_bump(stored_checksum, computed_checksum) -> bool:
    return str(stored_checksum or "") != str(computed_checksum or "")


def latest_actions(changes):
    """Collapse change rows into {person_id: action}, last row wins."""
    actions = {}
    for row in changes:
        person_id = row.get("person_id")
        if person_id:
            actions[str(person_id)] = row.get("action") or "Upsert"
    return actions
