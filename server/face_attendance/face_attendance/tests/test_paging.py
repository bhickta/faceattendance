import importlib.util
from datetime import date
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "paging.py"
spec = importlib.util.spec_from_file_location("paging", MODULE_PATH)
paging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paging)


def test_cursor_round_trip_and_tamper_rejection():
    cursor = paging.encode_cursor({"captured_at": "2026-12-19 08:00:00", "name": "E1"}, "secret")
    assert paging.decode_cursor(cursor, "secret") == {
        "captured_at": "2026-12-19 08:00:00",
        "name": "E1",
    }
    tampered = cursor[:-1] + ("0" if cursor[-1] != "0" else "1")
    for bad, secret in (
        (tampered, "secret"),
        (cursor, "other-secret"),
        ("garbage", "secret"),
        ("", "secret"),
        (None, "secret"),
    ):
        try:
            paging.decode_cursor(bad, secret)
        except ValueError:
            pass
        else:
            raise AssertionError(f"cursor accepted: {bad!r}")


def test_cursor_expiry():
    cursor = paging.encode_cursor({"name": "E1"}, "secret", expires_at=1000)
    assert paging.decode_cursor(cursor, "secret", now=999)["name"] == "E1"
    try:
        paging.decode_cursor(cursor, "secret", now=1001)
    except ValueError:
        pass
    else:
        raise AssertionError("expired cursor accepted")


def test_validate_window_caps_days():
    start, end, days = paging.validate_window(date(2026, 12, 1), date(2026, 12, 31))
    assert (start, end, days) == (date(2026, 12, 1), date(2026, 12, 31), 31)
    try:
        paging.validate_window(date(2026, 1, 1), date(2026, 4, 3))
    except ValueError as error:
        assert "maximum" in str(error)
    else:
        raise AssertionError("over-cap window accepted")
    try:
        paging.validate_window(date(2026, 12, 2), date(2026, 12, 1))
    except ValueError:
        pass
    else:
        raise AssertionError("inverted window accepted")


def test_limit_plus_one():
    rows = [1, 2, 3, 4]
    page, has_more = paging.limit_plus_one(rows, 2)
    assert page == [1, 2]
    assert has_more is True
    page, has_more = paging.limit_plus_one([1, 2], 2)
    assert page == [1, 2]
    assert has_more is False
    page, has_more = paging.limit_plus_one([1, 2], 1)
    assert page == [1]
    assert has_more is True
