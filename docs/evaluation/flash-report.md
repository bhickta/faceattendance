# Flash and batch quality report

- Date: 2026-12-19
- Decision: **FAIL / UNPROVEN — flash and batch lane remain OFF everywhere**
- Phase: real phase A (shadow on devices) and phase B (pilot sites) were **not run**. No real
  employee faces, no attack material and no volunteer sessions were collected, because the
  tickets require an owner-approved consent/retention policy and owner-named testers before any
  real-face data is handled.
- Dataset size: 0 real comparisons (synthetic unit traces only: flash policy property test over
  10,000 generated sequences, lane/fault-injection tests; no real faces).
- Devices: none (no physical reference phone attached; unit JVM tests only).
- Dates: not applicable (no pilot period).
- Intervals: not applicable (insufficient real data; no confidence interval can be quoted).
- Escalation rate: not measured.
- Confirm latency (median/p95): not measured on a device (JVM match scan 5,000 rows p50 0.496 ms /
  p95 0.620 ms is a matcher-only proxy, not end-to-end confirm time).
- Impostor accept rate / presentation-attack accepts per class (printed photo, phone screen, tablet
  video): not measured; 0 of 0 attempts is **unproven** — rule-of-three lower attempts requirement
  is 300 per class.
- Genuine first-attempt success / final success: not measured.
- Shadow disagreements: 0 observed only because no shadow pilot ran; this is not evidence of zero
  disagreements.
- Rule engine: `tools/evaluation/flash_noninferiority.py` passes on a synthetic fixture and exits
  non-zero on small/unproven or failing data; against empty real data it exits non-zero.
- What these numbers do not cover: everything real — demographics, lighting, backlight, masks,
  glasses, ageing, device cameras, real replay/print/screen attacks, large rosters.

## Rollout gate

Phase B is **blocked**. To change this result, the owner must approve a consent/retention policy,
name a tester and volunteers, run the attack protocol and phase A shadow comparison for 14 days,
export counts CSV, run `flash_non_inferiority.py`, and sign off a PASS report. Until then the
global `flash_mode_enabled` kill switch stays off and per-device `flash_mode` stays `Off`.

## Sign-off

Automated gate: **FAIL (UNPROVEN)** — flash stays Off.
Owner sign-off: ____________________  Date: ______________
