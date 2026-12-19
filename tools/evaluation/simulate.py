"""Score-distribution simulation and normal fitting for calibration."""

from __future__ import annotations

import random
from statistics import NormalDist


def generate_normal_scores(mean, sd, count, seed=1):
    rng = random.Random(seed)
    return [rng.gauss(mean, sd) for _ in range(count)]


def generate_synthetic_fixture(
    genuine_mean=0.85,
    genuine_sd=0.06,
    impostor_mean=0.25,
    impostor_sd=0.10,
    genuine_count=20000,
    impostor_count=20000,
    seed=1,
):
    return {
        "genuine": generate_normal_scores(genuine_mean, genuine_sd, genuine_count, seed),
        "impostor": generate_normal_scores(impostor_mean, impostor_sd, impostor_count, seed + 1),
        "params": {
            "genuine_mean": genuine_mean,
            "genuine_sd": genuine_sd,
            "impostor_mean": impostor_mean,
            "impostor_sd": impostor_sd,
        },
    }


def fit_normal(scores):
    if not scores:
        return 0.0, 1.0
    mean = sum(scores) / len(scores)
    variance = sum((value - mean) ** 2 for value in scores) / max(1, len(scores) - 1)
    return mean, variance**0.5


def analytic_frr(threshold, genuine_mean, genuine_sd):
    return NormalDist(genuine_mean, genuine_sd).cdf(threshold)


def analytic_far(threshold, impostor_mean, impostor_sd):
    return 1.0 - NormalDist(impostor_mean, impostor_sd).cdf(threshold)


def project_probe_far(per_comparison_far, roster_size):
    """Project probe FAR against roster_size-1 impostors: 1 - (1 - f)^(N - 1)."""
    comparisons = max(0, int(roster_size) - 1)
    return 1.0 - (1.0 - float(per_comparison_far)) ** comparisons


def threshold_for_target_probe_far(impostor_mean, impostor_sd, target_probe_far, roster_size):
    comparisons = max(1, int(roster_size) - 1)
    per_comparison = 1.0 - (1.0 - float(target_probe_far)) ** (1.0 / comparisons)
    return NormalDist(impostor_mean, impostor_sd).inv_cdf(1.0 - per_comparison)


def simulate_probe_far(impostor_scores, roster_size, probes=1000, seed=1):
    """Resample N-1 impostor scores per probe and count probes with any accept at 0? Caller threshold."""
    raise NotImplementedError("use simulate_probe_far_at_threshold")


def simulate_probe_far_at_threshold(impostor_scores, threshold, roster_size, probes=1000, seed=1):
    if not impostor_scores or roster_size <= 1:
        return 0.0
    rng = random.Random(seed)
    accepted = 0
    comparisons = int(roster_size) - 1
    for _ in range(probes):
        sample = rng.sample(impostor_scores, min(comparisons, len(impostor_scores)))
        if any(score >= threshold for score in sample):
            accepted += 1
    return accepted / probes
