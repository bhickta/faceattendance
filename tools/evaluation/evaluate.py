#!/usr/bin/env python3
"""Threshold calibration harness on synthetic or labelled score fixtures.

Computes genuine/impostor score distributions, ROC points, FRR and FAR for
roster sizes 25, 200, 1,500 and 5,000, and writes a Markdown report with
bootstrap confidence intervals. No personal data is needed for synthetic runs.
"""

from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

try:
    from . import simulate
except ImportError:  # running as a script
    import simulate

ROSTER_BANDS = (25, 200, 1500, 5000)
DEFAULT_TARGET_PROBE_FAR = 1e-5
DEFAULT_TARGET_FRR = 0.03
DEFAULT_RESAMPLES = 1000


def roc_points(genuine, impostor, thresholds):
    points = []
    for threshold in thresholds:
        frr = empirical_frr(genuine, threshold)
        far = empirical_far(impostor, threshold)
        points.append({"threshold": threshold, "frr": frr, "far": far})
    return points


def empirical_frr(genuine, threshold):
    if not genuine:
        return 0.0
    return sum(1 for score in genuine if score < threshold) / len(genuine)


def empirical_far(impostor, threshold):
    if not impostor:
        return 0.0
    return sum(1 for score in impostor if score >= threshold) / len(impostor)


def bootstrap_ci(values, statistic, resamples=DEFAULT_RESAMPLES, seed=1, alpha=0.05):
    """Bootstrap percentile confidence interval for statistic(values)."""
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    size = len(values)
    estimates = []
    for _ in range(int(resamples)):
        sample = [values[rng.randrange(size)] for _ in range(size)]
        estimates.append(float(statistic(sample)))
    estimates.sort()
    lower_index = max(0, int((alpha / 2) * (len(estimates) - 1)))
    upper_index = min(len(estimates) - 1, int((1 - alpha / 2) * (len(estimates) - 1)))
    return estimates[lower_index], estimates[upper_index]


def evaluate_distribution(
    genuine,
    impostor,
    rosters=ROSTER_BANDS,
    target_probe_far=DEFAULT_TARGET_PROBE_FAR,
    target_frr=DEFAULT_TARGET_FRR,
    resamples=DEFAULT_RESAMPLES,
    seed=1,
):
    genuine_mean, genuine_sd = simulate.fit_normal(genuine)
    impostor_mean, impostor_sd = simulate.fit_normal(impostor)
    bands = []
    for roster_size in rosters:
        threshold = simulate.threshold_for_target_probe_far(
            impostor_mean, impostor_sd, target_probe_far, roster_size
        )
        per_comparison_far = simulate.analytic_far(threshold, impostor_mean, impostor_sd)
        frr = simulate.analytic_frr(threshold, genuine_mean, genuine_sd)
        frr_low, frr_high = bootstrap_ci(
            genuine,
            lambda sample, t=threshold: empirical_frr(sample, t),
            resamples=resamples,
            seed=seed,
        )
        far_low, far_high = bootstrap_ci(
            impostor,
            lambda sample, t=threshold: empirical_far(sample, t),
            resamples=resamples,
            seed=seed + 1,
        )
        bands.append(
            {
                "roster_size": roster_size,
                "threshold": round(threshold, 4),
                "target_probe_far": target_probe_far,
                "projected_probe_far": simulate.project_probe_far(
                    per_comparison_far, roster_size
                ),
                "projected_frr": frr,
                "frr_ci": [frr_low, frr_high],
                "empirical_far_ci": [far_low, far_high],
                "meets_frr_target": frr <= target_frr,
            }
        )
    return {
        "fit": {
            "genuine_mean": genuine_mean,
            "genuine_sd": genuine_sd,
            "impostor_mean": impostor_mean,
            "impostor_sd": impostor_sd,
        },
        "counts": {"genuine": len(genuine), "impostor": len(impostor)},
        "bands": bands,
        "confidence": "bootstrap 95% percentile intervals",
        "resamples": resamples,
    }


def write_report(path, result):
    lines = [
        "# Threshold calibration report (synthetic fixture)",
        "",
        "This report is generated from a score fixture. Synthetic numbers are not production",
        "evidence; real deployment data requires owner-approved consent and retention.",
        "",
        "## Dataset",
        "",
        f"- Genuine scores: {result['counts']['genuine']}",
        f"- Impostor scores: {result['counts']['impostor']}",
        f"- Fit: {result['fit']}",
        f"- Confidence: {result['confidence']} ({result['resamples']} resamples)",
        "",
        "## Thresholds by roster size",
        "",
        "| Roster size | Threshold | Projected probe FAR | Projected FRR | FRR 95% CI |",
        "| --- | --- | --- | --- | --- |",
    ]
    for band in result["bands"]:
        lines.append(
            f"| {band['roster_size']} | {band['threshold']:.4f} | "
            f"{band['projected_probe_far']:.3e} | {band['projected_frr']:.4%} | "
            f"[{band['frr_ci'][0]:.4f}, {band['frr_ci'][1]:.4f}] |"
        )
    lines += [
        "",
        "FAR projection uses `1 - (1 - f)^(N - 1)` where `f` is the one-to-one false accept rate.",
        "Rates below what the fixture supports are marked as modelled, not measured.",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def load_scores_csv(path):
    genuine = []
    impostor = []
    with Path(path).open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            score = float(row["score"])
            label = str(row.get("label", "")).strip().lower()
            if label in {"genuine", "same", "1", "true"}:
                genuine.append(score)
            elif label in {"impostor", "different", "0", "false"}:
                impostor.append(score)
    return genuine, impostor


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", help="CSV with label,score columns (synthetic fixture used if omitted)")
    parser.add_argument("--output", default="docs/evaluation/synthetic-report.md")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
    parser.add_argument("--genuine-count", type=int, default=5000)
    parser.add_argument("--impostor-count", type=int, default=5000)
    parser.add_argument("--target-far", type=float, default=DEFAULT_TARGET_PROBE_FAR)
    args = parser.parse_args(argv)
    if args.csv:
        genuine, impostor = load_scores_csv(args.csv)
    else:
        fixture = simulate.generate_synthetic_fixture(
            genuine_count=args.genuine_count,
            impostor_count=args.impostor_count,
            seed=args.seed,
        )
        genuine, impostor = fixture["genuine"], fixture["impostor"]
    result = evaluate_distribution(
        genuine,
        impostor,
        target_probe_far=args.target_far,
        resamples=args.resamples,
        seed=args.seed,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    write_report(output, result)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
