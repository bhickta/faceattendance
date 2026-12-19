import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "recognition.py"
spec = importlib.util.spec_from_file_location("recognition", MODULE_PATH)
recognition = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recognition)


def test_default_bands_cover_sizes_and_keep_todays_values():
    assert recognition.config_for_roster_size(25) == {
        "threshold": 0.72,
        "margin": 0.08,
        "liveness_threshold": 0.85,
        "band_max_roster": 100,
    }
    at_5000 = recognition.config_for_roster_size(5000)
    assert at_5000["threshold"] == 0.72
    assert at_5000["margin"] == 0.08
    assert at_5000["liveness_threshold"] == 0.85
    assert recognition.config_for_roster_size(6000)["band_max_roster"] == 5000


def test_band_selection_uses_roster_size_bands():
    bands = [
        {"max_roster": 100, "threshold": 0.70, "margin": 0.07, "liveness": 0.85},
        {"max_roster": 1000, "threshold": 0.74, "margin": 0.09, "liveness": 0.86},
        {"max_roster": 5000, "threshold": 0.78, "margin": 0.11, "liveness": 0.88},
    ]
    assert recognition.select_recognition_band(25, bands)["threshold"] == 0.70
    assert recognition.select_recognition_band(5000, bands)["threshold"] == 0.78
    assert recognition.select_recognition_band(100, bands)["threshold"] == 0.70
    assert recognition.select_recognition_band(101, bands)["threshold"] == 0.74


def test_low_confidence_band_is_off_by_default_and_checks_margin():
    assert recognition.is_low_confidence(0.01, 0) is False
    assert recognition.is_low_confidence(0.01, None) is False
    assert recognition.is_low_confidence(0.05, 0.10) is True
    assert recognition.is_low_confidence(0.10, 0.10) is False
    assert recognition.is_low_confidence(0.20, 0.10) is False
    assert recognition.is_low_confidence(None, 0.10) is False
    assert recognition.is_low_confidence("bad", 0.10) is False
    assert recognition.is_low_confidence(0.05, "bad") is False


def test_out_of_range_and_malformed_values_are_clamped_or_defaulted():
    bands = [
        {"max_roster": 100, "threshold": 0.1, "margin": 1.0, "liveness": "bad"},
        {"max_roster": 1000, "threshold": "bad", "margin": "bad", "liveness": 0.1},
    ]
    first = recognition.select_recognition_band(50, bands)
    assert first["threshold"] == recognition.MINIMUM_THRESHOLD
    assert first["margin"] == recognition.MAXIMUM_MARGIN
    assert first["liveness"] == recognition.DEFAULT_LIVENESS
    second = recognition.select_recognition_band(500, bands)
    assert second["threshold"] == recognition.DEFAULT_THRESHOLD
    assert second["margin"] == recognition.DEFAULT_MARGIN
    assert second["liveness"] == recognition.MINIMUM_LIVENESS
