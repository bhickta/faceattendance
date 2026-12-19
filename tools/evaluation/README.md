# Evaluation tools

Threshold calibration harness. **Synthetic fixtures only** by default; no personal data.

```bash
python -m pytest tools/evaluation -q
python tools/evaluation/evaluate.py --output /tmp/report.md --seed 1
```

`evaluate.py` fits genuine/impostor score distributions, computes ROC points, projects probe FAR
for roster sizes 25, 200, 1,500 and 5,000 using `1 - (1 - f)^(N - 1)`, picks a threshold per band for
a target probe FAR (default 1e-5), and reports bootstrap 95% confidence intervals.

`simulate.py` contains normal score generation, fitting, projection and resampling helpers.
Real-data collection, consent and retention are owner decisions and are not implemented here.
