## 1. Sign-in guard

- [x] 1.1 Rework `login_guard.py`: object ledger with `pending|ok|rejected|error` attempts pruned to 24 h, persisted totals, 300 s spacing (`LoginTooSoon`), fingerprint latch with the mode-600 salt, unreadable-ledger reset; tests for spacing across a restart, the latch surviving a restart, changed credentials getting exactly one attempt, success clearing the latch, salt mode 600, corrupt ledger
- [x] 1.2 Record outcomes in `GuardedNexiaHome.login()` (ok, rejected, error with no verdict) and pass the credentials to the guard in `__main__.py`; tests through the fake session: 401 latches and persists, 503 records `error` and doesn't latch, a 302 re-sign-in is recorded, no log record contains the password

## 2. Telemetry, Grafana and docs

- [x] 2.1 Replace `trane_logins_last_24h` with the `trane_logins_total{result}` counter and narrow `trane_login_blocked`; telemetry tests for both, including that a spacing refusal leaves `trane_login_blocked` at 0
- [x] 2.2 Add the Excess Trane Sign-ins alert (> 24 `ok` in 24 h, warning), update the blocked alert's text and the dashboard's sign-in panel; the Grafana test still passes
- [x] 2.3 Update `docs/metrics.md`, `docs/configuration.md`, `docs/operations.md`, `README.md` and `compose.yaml` comments for the new sign-in rules

## Workflow follow-up

- Run `openspec archive separate-sign-in-outcomes -y` as the last commit on the PR #1 branch (`feat/read-only-monitoring`; this follow-up shares that PR, so the branch name doesn't match the change name).
