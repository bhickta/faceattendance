"""Pure recognition threshold band selection and clamping (no Frappe import)."""

from __future__ import annotations

DEFAULT_THRESHOLD = 0.72
DEFAULT_MARGIN = 0.08
DEFAULT_LIVENESS = 0.85
MINIMUM_THRESHOLD = 0.55
MAXIMUM_THRESHOLD = 0.90
MINIMUM_MARGIN = 0.02
MAXIMUM_MARGIN = 0.20
MINIMUM_LIVENESS = 0.85
MAXIMUM_LIVENESS = 0.99

def _default_band(max_roster):
    return {
        "max_roster": max_roster,
        "threshold": DEFAULT_THRESHOLD,
        "margin": DEFAULT_MARGIN,
        "liveness": DEFAULT_LIVENESS,
    }


DEFAULT_BANDS = [_default_band(100), _default_band(1000), _default_band(5000)]


def is_low_confidence(margin, review_margin_below):
    """True only when the review band is enabled (> 0) and margin is strictly below it."""
    try:
        threshold = float(review_margin_below or 0)
    except (TypeError, ValueError):
        threshold = 0.0
    if threshold <= 0:
        return False
    if margin is None or margin == "":
        return False
    try:
        value = float(margin)
    except (TypeError, ValueError):
        return False
    if value != value or value in (float("inf"), float("-inf")):
        return False
    return value < threshold


def clamp_value(value, default, minimum, maximum):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return default
    return max(minimum, min(maximum, parsed))


def normalize_band(band):
    return {
        "max_roster": int(band.get("max_roster") or 0),
        "threshold": clamp_value(
            band.get("threshold"), DEFAULT_THRESHOLD, MINIMUM_THRESHOLD, MAXIMUM_THRESHOLD
        ),
        "margin": clamp_value(band.get("margin"), DEFAULT_MARGIN, MINIMUM_MARGIN, MAXIMUM_MARGIN),
        "liveness": clamp_value(
            band.get("liveness"), DEFAULT_LIVENESS, MINIMUM_LIVENESS, MAXIMUM_LIVENESS
        ),
    }


def select_recognition_band(roster_size, bands=None):
    """Pick the first band whose max_roster covers roster_size, else the last band."""
    candidates = []
    for band in bands or []:
        normalized = normalize_band(band)
        if normalized["max_roster"] > 0:
            candidates.append(normalized)
    if not candidates:
        candidates = [normalize_band(band) for band in DEFAULT_BANDS]
    candidates.sort(key=lambda item: item["max_roster"])
    size = max(0, int(roster_size or 0))
    for band in candidates:
        if size <= band["max_roster"]:
            return band
    return candidates[-1]


def config_for_roster_size(roster_size, bands=None):
    band = select_recognition_band(roster_size, bands)
    return {
        "threshold": band["threshold"],
        "margin": band["margin"],
        "liveness_threshold": band["liveness"],
        "band_max_roster": band["max_roster"],
    }
