"""Per-worker embedding index cache and enrollment locking."""

from __future__ import annotations

import time
from contextlib import contextmanager

from face_attendance.embedding_index import EmbeddingIndex, classify_similarity

_INDEX_CACHE = {}
_ENROLL_LOCK = "face_attendance_enroll"
_BUILD_LOCK_TIMEOUT_SECONDS = 10
_ENROLL_LOCK_TIMEOUT_SECONDS = 30


def decide_duplicate(index, probe, threshold, review_floor, exclude_id=None):
    """Classify a probe against the index; never returns another employee's vector."""
    matches = [match for match in index.top_k(probe, 6) if match[0] != exclude_id]
    if not matches:
        return {"status": "clear"}
    closest_id, score = matches[0]
    status = classify_similarity(score, threshold, review_floor)
    if status == "clear":
        return {"status": "clear"}
    return {
        "status": status,
        "closest_employee": closest_id,
        "score": round(float(score), 3),
    }


def _cache_object():
    import frappe

    cache = getattr(frappe, "cache", None)
    if cache is None:
        return None
    if not hasattr(cache, "lock"):
        try:
            cache = cache()
        except Exception:
            return None
    return cache


def _make_lock(name, timeout):
    cache = _cache_object()
    if cache is None:
        return None
    lock_factory = getattr(cache, "lock", None)
    if not callable(lock_factory):
        return None
    try:
        return lock_factory(name, timeout=timeout)
    except TypeError:
        try:
            return lock_factory(name, expire=timeout)
        except Exception:
            return None


@contextmanager
def named_lock(name, timeout=_ENROLL_LOCK_TIMEOUT_SECONDS):
    """Yield True when the named lock is held; False when it could not be obtained."""
    import frappe

    lock = _make_lock(name, timeout)
    if lock is None:
        # Fallback documented by the ticket: lock the single settings row.
        frappe.db.sql(
            """select name from `tabSingles`
               where doctype = 'Face Attendance Settings' limit 1 for update"""
        )
        yield True
        return
    acquired = False
    try:
        acquire = getattr(lock, "acquire", None)
        if callable(acquire):
            try:
                acquired = bool(acquire(blocking=True, blocking_timeout=timeout))
            except TypeError:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    try:
                        acquired = bool(acquire(blocking=False))
                    except Exception:
                        acquired = False
                    if acquired:
                        break
                    time.sleep(0.2)
        elif hasattr(lock, "__enter__"):
            lock.__enter__()
            acquired = True
        else:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                release = getattr(lock, "release", None)
                if callable(release):
                    release()
                elif hasattr(lock, "__exit__"):
                    lock.__exit__(None, None, None)
            except Exception:
                pass


def enrollment_lock(timeout=_ENROLL_LOCK_TIMEOUT_SECONDS):
    return named_lock(_ENROLL_LOCK, timeout)


def _version_key(model_version):
    import frappe

    if frappe.db.table_exists("Roster Version"):
        value = frappe.db.get_value("Roster Version", "__global__", "version")
        if value is None:
            return "global:0"
        return f"global:{value}"
    row = frappe.db.sql(
        """select coalesce(max(modified), '') as modified, count(*) as total
           from `tabBiometric Template`
           where enabled = 1 and model_version = %s""",
        (model_version,),
        as_dict=True,
    )[0]
    return f"scan:{row.modified}:{row.total}"


def _load_rows(model_version):
    import frappe

    return frappe.get_all(
        "Biometric Template",
        filters={"enabled": 1, "model_version": model_version},
        fields=["employee", "embedding"],
        limit_page_length=0,
    )


def _build(model_version):
    import frappe

    rows = _load_rows(model_version)
    index = EmbeddingIndex.build(rows)
    skipped = getattr(index, "skipped", 0)
    if skipped:
        frappe.logger("face_attendance").warning(
            "Skipped %s invalid stored embeddings while building index", skipped
        )
    return index


def get_index(model_version):
    """Return the current embedding index, rebuilding when the roster version changes."""
    version = _version_key(model_version)
    cached = _INDEX_CACHE.get(model_version)
    if cached and cached["version"] == version:
        return cached["index"]
    with named_lock(f"face_attendance_index_build:{model_version}", _BUILD_LOCK_TIMEOUT_SECONDS) as held:
        if not held:
            return _build(model_version)
        version = _version_key(model_version)
        cached = _INDEX_CACHE.get(model_version)
        if cached and cached["version"] == version:
            return cached["index"]
        index = _build(model_version)
        _INDEX_CACHE[model_version] = {"version": version, "index": index}
        return index


def clear_cache(model_version=None):
    if model_version is None:
        _INDEX_CACHE.clear()
    else:
        _INDEX_CACHE.pop(model_version, None)
