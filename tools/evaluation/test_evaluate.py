import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evaluate
import simulate


def test_analytic_far_and_frr_match_empirical_fixture_within_five_percent(tmp_path):
    fixture = simulate.generate_synthetic_fixture(
        genuine_count=200_000,
        impostor_count=200_000,
        seed=3,
    )
    genuine = fixture["genuine"]
    impostor = fixture["impostor"]
    far_threshold = 0.50
    analytic_far = simulate.analytic_far(far_threshold, 0.25, 0.10)
    empirical_far = evaluate.empirical_far(impostor, far_threshold)
    assert abs(empirical_far - analytic_far) / analytic_far < 0.05

    frr_threshold = 0.78
    analytic_frr = simulate.analytic_frr(frr_threshold, 0.85, 0.06)
    empirical_frr = evaluate.empirical_frr(genuine, frr_threshold)
    assert abs(empirical_frr - analytic_frr) / analytic_frr < 0.05

    result = evaluate.evaluate_distribution(
        genuine[:5000],
        impostor[:5000],
        resamples=200,
        seed=1,
    )
    assert [band["roster_size"] for band in result["bands"]] == [25, 200, 1500, 5000]
    report_path = tmp_path / "report.md"
    evaluate.write_report(report_path, result)
    text = report_path.read_text(encoding="utf-8")
    for roster in (25, 200, 1500, 5000):
        assert f"| {roster} |" in text
    assert "95% CI" in text


def test_probe_far_projection_matches_formula():
    f = 1e-6
    assert abs(simulate.project_probe_far(f, 25) - (1 - (1 - f) ** 24)) < 1e-15
    assert simulate.project_probe_far(0.0, 5000) == 0.0


def test_threshold_for_target_probe_far_meets_target():
    target = 1e-5
    threshold = simulate.threshold_for_target_probe_far(0.25, 0.10, target, 5000)
    per_comparison = simulate.analytic_far(threshold, 0.25, 0.10)
    projected = simulate.project_probe_far(per_comparison, 5000)
    assert abs(projected - target) / target < 1e-3


def test_evaluation_is_deterministic_with_fixed_seed():
    fixture = simulate.generate_synthetic_fixture(genuine_count=2000, impostor_count=2000, seed=5)
    first = evaluate.evaluate_distribution(
        fixture["genuine"], fixture["impostor"], resamples=100, seed=2
    )
    second = evaluate.evaluate_distribution(
        fixture["genuine"], fixture["impostor"], resamples=100, seed=2
    )
    assert first == second
    assert first["bands"][0]["threshold"] < first["bands"][-1]["threshold"]
