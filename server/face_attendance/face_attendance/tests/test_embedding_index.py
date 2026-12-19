import base64
import importlib.util
import math
import random
import struct
from pathlib import Path

import numpy as np

MODULE_PATH = Path(__file__).resolve().parents[1] / "embedding_index.py"
spec = importlib.util.spec_from_file_location("embedding_index", MODULE_PATH)
embedding_index = importlib.util.module_from_spec(spec)
spec.loader.exec_module(embedding_index)
EmbeddingIndex = embedding_index.EmbeddingIndex


def encode(values):
    raw = struct.pack(f"<{len(values)}f", *values)
    return base64.b64encode(raw).decode("ascii")


def unit_vector(rng):
    values = [rng.gauss(0.0, 1.0) for _ in range(256)]
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values]


def legacy_loop(probe, rows, k=3):
    scores = []
    for identifier, values in rows:
        score = sum(left * right for left, right in zip(probe, values, strict=True))
        scores.append((identifier, score))
    ranked = sorted(scores, key=lambda item: (-item[1], item[0]))
    return ranked[:k]


def test_top_k_parity_with_legacy_python_loop():
    rng = random.Random(7)
    rows = []
    encoded_rows = []
    for index in range(200):
        values = unit_vector(rng)
        rows.append((f"EMP-{index}", values))
        encoded_rows.append({"employee": f"EMP-{index}", "embedding": encode(values)})
    index = EmbeddingIndex.build(encoded_rows)
    for _ in range(50):
        probe = unit_vector(rng)
        expected = legacy_loop(probe, rows, 3)
        actual = index.top_k(probe, 3)
        assert [item[0] for item in actual] == [item[0] for item in expected]
        for (_, left), (_, right) in zip(actual, expected, strict=True):
            assert abs(left - right) < 1e-5


def test_empty_index_and_ties():
    empty = EmbeddingIndex.build([])
    assert empty.size == 0
    assert empty.top_k([0.0] * 256, 3) == []
    vector = unit_vector(random.Random(1))
    index = EmbeddingIndex.build(
        [
            {"employee": "A", "embedding": encode(vector)},
            {"employee": "B", "embedding": encode(vector)},
        ]
    )
    assert [item[0] for item in index.top_k(vector, 2)] == ["A", "B"]


def test_invalid_rows_skipped_and_counted():
    rng = random.Random(2)
    good = unit_vector(rng)
    bad_norm = [0.0] * 256
    bad_nan = [float("nan")] + good[1:]
    wrong_length = [1.0, 0.0]
    rows = [
        {"employee": "GOOD", "embedding": encode(good)},
        {"employee": "ZERO", "embedding": encode(bad_norm)},
        {"employee": "NAN", "embedding": encode(bad_nan)},
        {"employee": "SHORT", "embedding": encode(wrong_length)},
        {"employee": "GARBAGE", "embedding": "not base64"},
        {"employee": "MISSING"},
    ]
    index = EmbeddingIndex.build(rows)
    assert index.ids == ["GOOD"]
    assert index.skipped == 5
    assert len(index.top_k(good, 3)) == 1


def test_wrong_dimension_and_nonfinite_probe_rejected():
    index = EmbeddingIndex.build([])
    for probe in ([1.0, 2.0], [float("nan")] * 256):
        try:
            index.top_k(np.asarray(probe, dtype=np.float32), 3)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")


def test_threshold_band_logic():
    assert embedding_index.classify_similarity(0.72, 0.72, 0.60) == "block"
    assert embedding_index.classify_similarity(0.65, 0.72, 0.60) == "review"
    assert embedding_index.classify_similarity(0.59, 0.72, 0.60) == "clear"


def test_decide_duplicate_bands_and_exclusion():
    import importlib.util as loader

    cache_path = Path(__file__).resolve().parents[1] / "embedding_cache.py"
    spec = loader.spec_from_file_location("face_attendance.embedding_cache", cache_path)
    module = loader.module_from_spec(spec)
    sys_modules = __import__("sys").modules
    sys_modules["face_attendance"] = __import__("types").ModuleType("face_attendance")
    sys_modules["face_attendance"].__path__ = [str(Path(__file__).resolve().parents[1])]
    spec.loader.exec_module(module)
    rng = random.Random(11)
    base = unit_vector(rng)
    near = unit_vector(rng)
    # Make a vector with known cosine 0.65 to base: near direction blended.
    blend = [0.65 * base[i] + math.sqrt(1 - 0.65**2) * near[i] for i in range(256)]
    norm = math.sqrt(sum(value * value for value in blend))
    blend = [value / norm for value in blend]
    index = EmbeddingIndex.build(
        [
            {"employee": "BASE", "embedding": encode(base)},
            {"employee": "BLEND", "embedding": encode(blend)},
        ]
    )
    block = module.decide_duplicate(index, base, 0.72, 0.60)
    assert block["status"] == "block"
    assert block["closest_employee"] == "BASE"
    assert block["score"] == 1.0
    review = module.decide_duplicate(index, blend, 0.72, 0.60, exclude_id="BLEND")
    assert review["status"] == "review"
    assert review["closest_employee"] == "BASE"
    block_other = module.decide_duplicate(index, blend, 0.72, 0.60, exclude_id="BASE")
    assert block_other["status"] == "block"
    far = module.decide_duplicate(index, [-v for v in base], 0.72, 0.60)
    assert far == {"status": "clear"}
    excluded = module.decide_duplicate(index, base, 0.72, 0.60, exclude_id="BASE")
    assert excluded["closest_employee"] == "BLEND"
    assert excluded["status"] == "review"
    assert round(excluded["score"], 3) == excluded["score"]


def test_settings_threshold_validation_and_defaults():
    settings_path = (
        Path(__file__).resolve().parents[1]
        / "face_attendance"
        / "doctype"
        / "face_attendance_settings"
        / "face_attendance_settings.py"
    )
    spec = importlib.util.spec_from_file_location("face_attendance_settings", settings_path)
    settings = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(settings)
    assert settings.validate_duplicate_thresholds(0.72, 0.60) == (0.72, 0.60)
    assert settings.validate_duplicate_thresholds(None, None) == (0.72, 0.60)
    for bad in [(0.5, 0.6), (0.72, 0.72), (1.2, 0.6), (0.72, 0.0)]:
        try:
            settings.validate_duplicate_thresholds(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad}")
