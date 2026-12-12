## Why

The owner pointed out that "successful logins and failed logins are different".
The first version capped every sign-in attempt at 6 per 24 hours. But account
lockout comes from failed sign-ins, while successful ones only matter as a sign
of a restart loop. The rejection latch also lived in memory, so each restart
with the same wrong password spent another failed attempt against the account.

## What Changes

- **Rejected credentials latch persistently.** A rejection is stored in the
  ledger as a fingerprint of the credentials (HMAC-SHA256 of username, NUL,
  password, with a random 32-byte salt in `$TRANE_DATA_DIR/login.salt`, mode
  600). The same credentials are never tried again, across restarts. Changed
  credentials get one attempt; a successful sign-in clears the latch.
- **No daily cap on sign-ins.** Instead, at least 300 s must pass between
  sign-in attempts, persisted across restarts, as loop protection. A refusal
  makes the poll result `auth` and the poller backs off as before.
- **Errors without a verdict** (HTTP 5xx, timeouts, connection errors) are
  neither successes nor rejections; the normal backoff and the 300 s spacing
  apply.
- **Ledger format** becomes an object holding recent attempts as
  `{"t": <epoch>, "result": "pending|ok|rejected|error"}`, the rejected
  fingerprint, and running totals per result. Nothing is deployed, so the old
  plain-timestamp list is not migrated; an unreadable ledger is reset.
- **BREAKING (metrics):** `trane_logins_last_24h` is replaced by the counter
  `trane_logins_total{result="ok|rejected|error"}`. Its totals are kept in the
  ledger, so a restart loop shows up as an increase instead of a reset.
  `trane_login_blocked` now means only that the current credentials are
  latched.
- Grafana: a new warning alert, Excess Trane Sign-ins, when more than 24
  successful sign-ins happen in 24 hours (the threshold lives in the alert, not
  the code); the sign-in panel and the blocked alert's text are updated.

**Sign-in attempts.** This changes when they happen. Before: at most 6 in any
24 hours. After: at most one every 300 s, never again with credentials Trane
rejected, and one try for changed credentials. A restart loop with good
credentials can now sign in up to 288 times a day instead of 6; the 300 s
spacing and the Excess Sign-ins alert are the protection against that.

**Thermostat setters.** None.

**Metric names and labels.** `trane_logins_last_24h` is removed;
`trane_logins_total` is added with label `result` = `ok`, `rejected`, `error`.
The meaning of `trane_login_blocked` narrows as above.

**Environment variables.** None added or changed. A new file,
`login.salt`, appears in `TRANE_DATA_DIR`.

### Out of scope

- Telling Trane-side lockouts apart from wrong passwords (Trane's responses for
  each are unknown).
- Any change to the read path, backoff or snapshot mapping.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `cloud-polling`: the ledger, spacing, persistent latch and poll results.
- `telemetry-contract`: the sign-in metrics.
- `watchdog-configuration`: the salt file in the data directory.

## Impact

`trane_watchdog/login_guard.py`, `trane_client.py`, `telemetry.py`,
`__main__.py`, their tests, `grafana/trane.yaml` and `grafana/trane.json`, and
the docs.
