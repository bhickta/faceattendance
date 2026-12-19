# Load-test tools

Repeatable synthetic seed and traffic driver for measuring Face Attendance capacity.

## Safety

- These tools write thousands of rows. They refuse to run unless the target Frappe site has
  `developer_mode` enabled or the explicit `--i-know-this-is-a-test-site` flag is passed. The
  seed also refuses if any existing Employee is not prefixed `LT-`.
- Use a disposable site only. Never point these tools at production.
- `keys.json` holds synthetic device private keys and is git-ignored.

## Seed

```bash
python tools/loadtest/seed.py --site test.localhost \
  --sites 10 --devices-per-site 1 --employees 200 --events 1000 \
  --i-know-this-is-a-test-site
```

Run it twice with the same arguments: the second run must print `added 0`. All generated names are
deterministic (`LT-SITE-*`, `LT-<site>-<n>`, `LT-EMP-*`, `LT-E-*`).

## Driver

`drive.py` signs request bodies with the synthetic device keys and replays `sync_state`,
`sync_roster` and `submit_events` at a target rate with jitter.
