# Flash attack-test protocol

Purpose: collect presentation-attack attempts at a test kiosk (never production) without storing
images or personal data. Only staff volunteers or consented material; the owner names the tester and
signs off the report.

## Materials

- Printed colour photo of a consented volunteer (head and shoulders, gate-distance crop).
- Phone screen showing a still photo.
- Tablet screen playing a short video/replay.
- Test kiosk at a test site; distances 0.5, 1.0 and 1.5 m; normal, bright backlight and dim light.

## Procedure

1. For each attack class and each of 3 devices, attempt 100 presentations (300 attempts per class
   minimum): printed photo, phone screen, tablet video. Record only the count accepted/rejected/
   escalated; never save frames or crops.
2. Run the same protocol on the legacy flow and the flash flow on the same day and devices.
3. Export aggregate counts as CSV columns: `type,mode,outcome,latency_ms,attack_class,person`
   (person may be anonymised; no names in the file).
4. Run `python tools/evaluation/flash_noninferiority.py --input counts.csv --output docs/evaluation/flash-report.md`.
5. Phase B rollout is blocked unless the report says PASS for phase A / pilot criteria.

## Acceptance

- Zero flash accepts per attack class out of at least 300 attempts; never higher than legacy.
- Any accepted attack or any "different person" shadow disagreement blocks rollout for investigation.
- Report states the rule-of-three limit honestly (about 1% upper bound at 0/300); it is not a claim of
  general deepfake or 3D-mask safety.
