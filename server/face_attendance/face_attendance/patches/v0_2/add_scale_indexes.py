"""Create only scale indexes proven useful by EXPLAIN in docs/capacity-baseline.md.

The candidate list is intentionally empty until ticket
`baseline-load-harness-and-indexes` S3 saves before/after EXPLAIN output for a
seeded site. Each entry added later must be a tuple
``(doctype, fields, index_name)`` and is created idempotently by checking
``information_schema.statistics`` first.
"""

from __future__ import annotations

MEASURED_INDEXES: list[tuple[str, list[str], str]] = []


def add_index_if_missing(doctype: str, fields: list[str], index_name: str) -> bool:
    """Add a Frappe index once; return True when it was created."""
    import frappe

    table = f"tab{doctype}"
    existing = frappe.db.sql(
        """select count(*) from information_schema.statistics
        where table_schema = database() and table_name = %s and index_name = %s""",
        (table, index_name),
    )[0][0]
    if existing:
        return False
    frappe.db.add_index(doctype, fields, index_name=index_name)
    return True


def execute():
    for doctype, fields, index_name in MEASURED_INDEXES:
        add_index_if_missing(doctype, fields, index_name)
