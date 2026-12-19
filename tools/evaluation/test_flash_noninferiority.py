import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import flash_noninferiority as fi


def good_stats():
    return {
        "rows": 1,
        "malformed": 0,
        "impostor": {
            "flash": {"accepted": 0, "attempts": 1_000_000},
            "legacy": {"accepted": 100, "attempts": 1_000_000},
        },
        "attack": {
            attack_class: {
                "flash": {"accepted": 0, "attempts": 300},
                "legacy": {"accepted": 1, "attempts": 300},
            }
            for attack_class in ("printed", "screen", "video")
        },
        "genuine": {
            "flash": {
                "first_success": 920,
                "escalated": 70,
                "final_success": 990,
                "attempts": 1000,
                "latencies_ms": [i * 1.0 for i in range(1, 1001)],
            },
            "legacy": {"final_success": 980, "attempts": 1000},
        },
    }


def test_wilson_interval_hand_calculation():
    low, high = fi.wilson_interval(0, 300)
    assert low < 1e-12
    # Rule of three: upper bound about 0.0127 for 95% Wilson on 0/300.
    assert 0.011 <= high <= 0.014
    low, high = fi.wilson_interval(50, 100)
    assert 0.4038 <= low <= 0.405
    assert 0.596 <= high <= 0.597


def test_newcombe_difference_interval():
    diff, lower, upper = fi.newcombe_difference(0, 1_000_000, 100, 1_000_000)
    assert diff < 0
    assert lower <= diff <= upper


def test_rules_pass_on_non_inferior_counts_and_are_deterministic():
    first = fi.evaluate_rules(good_stats())
    second = fi.evaluate_rules(good_stats())
    assert first == second
    assert first["passed"] is True
    assert all(rule["status"] == "pass" for rule in first["rules"])


def test_rules_fail_when_any_rule_fails():
    stats = good_stats()
    stats["genuine"]["flash"]["escalated"] = 300
    stats["genuine"]["flash"]["first_success"] = 700
    result = fi.evaluate_rules(stats)
    assert result["passed"] is False
    statuses = {rule["name"]: rule["status"] for rule in result["rules"]}
    assert statuses["escalation_rate"] == "fail"
    assert statuses["genuine_first_attempt_success"] == "fail"


def test_small_pilot_is_unproven_and_exits_non_zero(tmp_path):
    csv_path = tmp_path / "pilot.csv"
    rows = [
        {"type": "genuine", "mode": "flash", "outcome": "accepted", "latency_ms": "1000", "attack_class": ""},
        {"type": "genuine", "mode": "legacy", "outcome": "accepted", "latency_ms": "", "attack_class": ""},
        {"type": "impostor", "mode": "flash", "outcome": "rejected", "latency_ms": "", "attack_class": ""},
        {"type": "impostor", "mode": "legacy", "outcome": "rejected", "latency_ms": "", "attack_class": ""},
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["type", "mode", "outcome", "latency_ms", "attack_class"])
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "report.md"
    exit_code = fi.main(["--input", str(csv_path), "--output", str(output)])
    assert exit_code == 1
    text = output.read_text(encoding="utf-8")
    assert "unproven" in text.lower() or "FAIL" in text


def test_malformed_rows_over_one_percent_fail(tmp_path):
    csv_path = tmp_path / "bad.csv"
    rows = [{"type": "genuine", "mode": "flash", "outcome": "accepted", "latency_ms": "10", "attack_class": ""}]
    rows += [{"type": "bogus", "mode": "flash", "outcome": "accepted", "latency_ms": "", "attack_class": ""}] * 3
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["type", "mode", "outcome", "latency_ms", "attack_class"])
        writer.writeheader()
        writer.writerows(rows)
    stats = fi.parse_rows(rows)
    assert stats["malformed"] == 3
    result = fi.evaluate_rules(good_stats() | {"malformed": stats["malformed"], "rows": stats["rows"]})
    statuses = {rule["name"]: rule["status"] for rule in result["rules"]}
    assert statuses["malformed_rows"] == "fail"
    assert result["passed"] is False
