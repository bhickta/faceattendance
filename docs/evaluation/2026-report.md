# Threshold calibration report (synthetic fixture)

- Date: 2026-12-19
- Dataset: synthetic score fixture (20,000 genuine + 20,000 impostor scores, seed 1)
- Devices: none (synthetic distributions; no employee faces or real devices used)
- Report command: `python tools/evaluation/evaluate.py --output docs/evaluation/2026-report.md --seed 1 --resamples 1000 --genuine-count 20000 --impostor-count 20000`

This report is generated from a score fixture. Synthetic numbers are not production
evidence; real deployment data requires owner-approved consent and retention. The synthetic
target-FAR thresholds imply very high FRR at large rosters, so **defaults are kept unchanged**
and calibrated bands are not enabled.

## Dataset

- Genuine scores: 20000
- Impostor scores: 20000
- Fit: {'genuine_mean': 0.8497744688367318, 'genuine_sd': 0.059901101715205796, 'impostor_mean': 0.25065483746552364, 'impostor_sd': 0.09960492954196645}
- Confidence: bootstrap 95% percentile intervals (1000 resamples)

## Thresholds by roster size

| Roster size | Threshold | Projected probe FAR | Projected FRR | FRR 95% CI |
| --- | --- | --- | --- | --- |
| 25 | 0.7414 | 1.000e-05 | 3.5270% | [0.0321, 0.0372] |
| 200 | 0.7811 | 1.000e-05 | 12.5912% | [0.1221, 0.1315] |
| 1500 | 0.8166 | 1.000e-05 | 28.9693% | [0.2822, 0.2945] |
| 5000 | 0.8367 | 1.000e-05 | 41.3910% | [0.4052, 0.4188] |

FAR projection uses `1 - (1 - f)^(N - 1)` where `f` is the one-to-one false accept rate.
Rates below what the fixture supports are marked as modelled, not measured.
