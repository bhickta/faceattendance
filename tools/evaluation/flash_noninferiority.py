#!/usr/bin/env python3
"""Non-inferiority checks for flash mode against the legacy flow.

Reads an exported CSV of counts/rows with columns:
  type (genuine|impostor|attack), mode (legacy|flash), outcome
  (accepted|rejected|escalated|escalated_accepted), latency_ms (optional), attack_class (optional),
  person (optional).

Outputs Wilson confidence intervals, rule checks from the decision policy and a Markdown report.
Returns non-zero when any rule fails, data cannot support the claim ("unproven"), or more than 1% of
rows are malformed. Deterministic for the same input.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

DEFAULT_TARGETS = {
    "minimum_attempts_per_attack_class": 300,
    "maximum_impostor_rate": 1e-4,
    "minimum_first_attempt_success": 0.90,
    "maximum_escalation_rate": 0.15,
    "maximum_median_confirm_ms": 1500.0,
    "maximum_p95_confirm_ms": 3000.0,
}

VALID_TYPES = {"genuine", "impostor", "attack"}
VALID_MODES = {"legacy", "flash"}
VALID_OUTCOMES = {"accepted", "rejected", "escalated", "escalated_accepted"}
Z_95 = 1.959963984540054


def wilson_interval(successes, total, z=Z_95):
    """Wilson score interval for a binomial proportion; total=0 returns (0, 1)."""
    if total <= 0:
        return (0.0, 1.0)
    p = successes / total
    denominator = 1.0 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = (z / denominator) * math.sqrt(
        (p * (1.0 - p) / total) + (z * z / (4.0 * total * total))
    )
    return (max(0.0, center - margin), min(1.0, center + margin))


def newcombe_difference(successes_a, total_a, successes_b, total_b, z=Z_95):
    """Newcombe Wilson hybrid interval for p_a - p_b."""
    if total_a <= 0 or total_b <= 0:
        return (0.0, -1.0, 1.0)
    p_a = successes_a / total_a
    p_b = successes_b / total_b
    low_a, high_a = wilson_interval(successes_a, total_a, z)
    low_b, high_b = wilson_interval(successes_b, total_b, z)
    difference = p_a - p_b
    lower = difference - math.sqrt((p_a - low_a) ** 2 + (high_b - p_b) ** 2)
    upper = difference + math.sqrt((high_a - p_a) ** 2 + (p_b - low_b) ** 2)
    return difference, lower, upper


def percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = fraction * (len(ordered) - 1)
    lower = int(math.floor(rank))
    upper = int(math.ceil(rank))
    if lower == upper:
        return float(ordered[lower])
    weight = rank - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def parse_rows(rows):
    stats = {
        "impostor": {
            "flash": {"accepted": 0, "attempts": 0},
            "legacy": {"accepted": 0, "attempts": 0},
        },
        "attack": {},
        "genuine": {
            "flash": {
                "first_success": 0,
                "escalated": 0,
                "final_success": 0,
                "attempts": 0,
                "latencies_ms": [],
            },
            "legacy": {"final_success": 0, "attempts": 0},
        },
        "malformed": 0,
        "rows": 0,
    }

    def accept(value):
        return value in {"accepted", "accept", "success"}

    for row in rows:
        stats["rows"] += 1
        row_type = str(row.get("type") or "").strip().lower()
        mode = str(row.get("mode") or "").strip().lower()
        outcome = str(row.get("outcome") or "").strip().lower()
        if row_type not in VALID_TYPES or mode not in VALID_MODES or outcome not in VALID_OUTCOMES:
            stats["malformed"] += 1
            continue
        if row_type == "impostor":
            bucket = stats["impostor"][mode]
            bucket["attempts"] += 1
            if accept(outcome):
                bucket["accepted"] += 1
        elif row_type == "attack":
            attack_class = str(row.get("attack_class") or "").strip()
            if not attack_class:
                stats["malformed"] += 1
                stats["rows"] -= 1
                continue
            bucket = stats["attack"].setdefault(
                attack_class,
                {
                    "flash": {"accepted": 0, "attempts": 0},
                    "legacy": {"accepted": 0, "attempts": 0},
                },
            )
            bucket[mode]["attempts"] += 1
            if accept(outcome):
                bucket[mode]["accepted"] += 1
        else:
            bucket = stats["genuine"][mode]
            bucket["attempts"] += 1
            if mode == "flash":
                if outcome == "escalated":
                    bucket["escalated"] += 1
                elif outcome == "escalated_accepted":
                    bucket["escalated"] += 1
                    bucket["final_success"] += 1
                elif accept(outcome):
                    bucket["first_success"] += 1
                    bucket["final_success"] += 1
                latency = row.get("latency_ms")
                if latency not in (None, "") and accept(outcome):
                    try:
                        bucket["latencies_ms"].append(float(latency))
                    except (TypeError, ValueError):
                        stats["malformed"] += 1
            elif accept(outcome):
                bucket["final_success"] += 1
    return stats


def evaluate_rules(stats, targets=None):
    thresholds = dict(DEFAULT_TARGETS)
    if targets:
        thresholds.update(targets)
    rules = []

    flash_imp = stats["impostor"]["flash"]
    legacy_imp = stats["impostor"]["legacy"]
    diff, lower, upper = newcombe_difference(
        flash_imp["accepted"],
        flash_imp["attempts"],
        legacy_imp["accepted"],
        legacy_imp["attempts"],
    )
    flash_rate = flash_imp["accepted"] / flash_imp["attempts"] if flash_imp["attempts"] else 0.0
    legacy_rate = legacy_imp["accepted"] / legacy_imp["attempts"] if legacy_imp["attempts"] else 0.0
    flash_far_low, flash_far_high = wilson_interval(flash_imp["accepted"], flash_imp["attempts"])
    impostor_ok = flash_rate <= legacy_rate and upper <= 0.0
    rules.append(
        {
            "name": "impostor_not_worse_than_legacy",
            "status": "pass" if impostor_ok else "fail",
            "detail": (
                f"flash={flash_rate:.3e} legacy={legacy_rate:.3e} "
                f"diff={diff:.3e} 95% CI [{lower:.3e}, {upper:.3e}]"
            ),
        }
    )
    if flash_rate <= thresholds["maximum_impostor_rate"] and flash_far_high <= thresholds["maximum_impostor_rate"]:
        absolute_status = "pass"
    elif flash_rate <= thresholds["maximum_impostor_rate"]:
        absolute_status = "unproven"
    else:
        absolute_status = "fail"
    rules.append(
        {
            "name": "impostor_absolute_rate",
            "status": absolute_status,
            "detail": (
                f"flash={flash_rate:.3e} Wilson 95% [{flash_far_low:.3e}, {flash_far_high:.3e}] "
                f"target <= {thresholds['maximum_impostor_rate']:.1e}"
            ),
        }
    )

    attack_failures = []
    for attack_class, bucket in sorted(stats["attack"].items()):
        flash_attack = bucket["flash"]
        legacy_attack = bucket["legacy"]
        attempts_ok = flash_attack["attempts"] >= thresholds["minimum_attempts_per_attack_class"]
        accepted_ok = (
            flash_attack["accepted"] == 0
            and flash_attack["accepted"] <= legacy_attack["accepted"]
        )
        if not (attempts_ok and accepted_ok):
            attack_failures.append(
                f"{attack_class}: attempts={flash_attack['attempts']} "
                f"accepted={flash_attack['accepted']} legacy_accepted={legacy_attack['accepted']}"
            )
    rules.append(
        {
            "name": "presentation_attack_rates",
            "status": "pass" if not attack_failures else "fail",
            "detail": "all classes >=300 attempts and zero flash accepts"
            if not attack_failures
            else "; ".join(attack_failures),
        }
    )

    genuine_flash = stats["genuine"]["flash"]
    genuine_legacy = stats["genuine"]["legacy"]
    flash_attempts = max(1, genuine_flash["attempts"])
    first_rate = genuine_flash["first_success"] / flash_attempts
    escalation_rate = genuine_flash["escalated"] / flash_attempts
    final_flash_rate = genuine_flash["final_success"] / flash_attempts
    final_legacy_rate = (
        genuine_legacy["final_success"] / genuine_legacy["attempts"]
        if genuine_legacy["attempts"]
        else 1.0
    )
    rules.append(
        {
            "name": "genuine_first_attempt_success",
            "status": "pass" if first_rate >= thresholds["minimum_first_attempt_success"] else "fail",
            "detail": f"flash={first_rate:.3%} target >= {thresholds['minimum_first_attempt_success']:.1%}",
        }
    )
    rules.append(
        {
            "name": "escalation_rate",
            "status": "pass" if escalation_rate <= thresholds["maximum_escalation_rate"] else "fail",
            "detail": f"flash={escalation_rate:.3%} target <= {thresholds['maximum_escalation_rate']:.1%}",
        }
    )
    rules.append(
        {
            "name": "final_genuine_success",
            "status": "pass"
            if genuine_flash["attempts"] > 0 and final_flash_rate >= final_legacy_rate
            else "fail",
            "detail": f"flash={final_flash_rate:.3%} legacy={final_legacy_rate:.3%}",
        }
    )
    median_ms = percentile(genuine_flash["latencies_ms"], 0.50)
    p95_ms = percentile(genuine_flash["latencies_ms"], 0.95)
    rules.append(
        {
            "name": "confirm_median_latency",
            "status": "pass"
            if genuine_flash["latencies_ms"] and median_ms <= thresholds["maximum_median_confirm_ms"]
            else "fail",
            "detail": f"median={median_ms:.1f} ms target <= {thresholds['maximum_median_confirm_ms']:.0f} ms",
        }
    )
    rules.append(
        {
            "name": "confirm_p95_latency",
            "status": "pass"
            if genuine_flash["latencies_ms"] and p95_ms <= thresholds["maximum_p95_confirm_ms"]
            else "fail",
            "detail": f"p95={p95_ms:.1f} ms target <= {thresholds['maximum_p95_confirm_ms']:.0f} ms",
        }
    )

    malformed_rate = stats["malformed"] / stats["rows"] if stats["rows"] else 1.0
    rules.append(
        {
            "name": "malformed_rows",
            "status": "pass" if malformed_rate <= 0.01 else "fail",
            "detail": f"malformed={stats['malformed']} of {stats['rows']} ({malformed_rate:.3%}) limit 1%",
        }
    )
    passed = all(rule["status"] == "pass" for rule in rules)
    return {"passed": passed, "rules": rules, "stats": stats}


def read_rows(path):
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_report(path, result):
    lines = [
        "# Flash non-inferiority report",
        "",
        f"Overall: **{'PASS' if result['passed'] else 'FAIL'}**",
        "",
        "## Rules",
        "",
        "| Rule | Status | Detail |",
        "| --- | --- | --- |",
    ]
    for rule in result["rules"]:
        lines.append(f"| {rule['name']} | {rule['status']} | {rule['detail']} |")
    stats = result["stats"]
    lines += [
        "",
        "## Dataset counts",
        "",
        f"- Rows: {stats['rows']}, malformed: {stats['malformed']}",
        f"- Flash impostor: {stats['impostor']['flash']}",
        f"- Legacy impostor: {stats['impostor']['legacy']}",
        f"- Flash genuine: {stats['genuine']['flash']}",
        f"- Legacy genuine: {stats['genuine']['legacy']}",
        f"- Attacks: {stats['attack']}",
        "",
        "## Sign-off",
        "",
        "Owner sign-off: ____________________  Date: ______________",
        "",
    ]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="docs/evaluation/flash-report.md")
    parser.add_argument("--maximum-impostor-rate", type=float, default=1e-4)
    parser.add_argument("--minimum-first-attempt-success", type=float, default=0.90)
    parser.add_argument("--maximum-escalation-rate", type=float, default=0.15)
    args = parser.parse_args(argv)
    rows = read_rows(args.input)
    stats = parse_rows(rows)
    result = evaluate_rules(
        stats,
        {
            "maximum_impostor_rate": args.maximum_impostor_rate,
            "minimum_first_attempt_success": args.minimum_first_attempt_success,
            "maximum_escalation_rate": args.maximum_escalation_rate,
        },
    )
    write_report(args.output, result)
    print(f"{'PASS' if result['passed'] else 'FAIL'} {args.output}")
    for rule in result["rules"]:
        print(f"{rule['status']:8s} {rule['name']}: {rule['detail']}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
