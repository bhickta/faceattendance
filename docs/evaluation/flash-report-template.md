# Flash and batch quality report template

- Dataset: phase (A shadow / B pilot / C GA), sites, devices, dates.
- Phase A shadow comparisons: total pairs, SAME, DIFFERENT, UNDECIDED, ESCALATED. DIFFERENT must be 0.
- Impostor accept rates (flash vs legacy), Wilson/Newcombe 95% intervals, data-resolution note.
- Presentation-attack counts per class (printed photo, phone screen, tablet video), attempts and accepts.
- Genuine first-attempt success, escalation rate, final success (flash vs legacy).
- Confirm latency median and p95 (ms).
- Rule results from `tools/evaluation/flash_noninferiority.py`, including any UNPROVEN items.
- What the numbers do not cover (new attack materials, larger rosters, other devices).
- Rollout decision: PASS / FAIL / UNPROVEN.
- Owner sign-off: ____________________  Date: ______________
