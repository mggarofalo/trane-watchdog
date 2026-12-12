## MODIFIED Requirements

### Requirement: Watchdog health metrics
The watchdog SHALL always export `trane_poll_last_success_timestamp_seconds` (Unix time of the last successful poll, or the process start time before the first one), `trane_polls_total` (counter, label `result` ∈ `ok`, `not_modified`, `error`, `auth`), `trane_login_blocked` (1 when the current credentials are latched as rejected, else 0) and `trane_logins_total` (counter, label `result` ∈ `ok`, `rejected`, `error`, kept in the ledger so it doesn't reset on restart).

#### Scenario: Before the first poll succeeds
- **WHEN** the watchdog has started and no poll has succeeded
- **THEN** `trane_poll_last_success_timestamp_seconds` equals the process start time and `trane_login_blocked` is exported

#### Scenario: Restart keeps the sign-in count
- **WHEN** the process has recorded 3 successful sign-ins and restarts, then signs in again
- **THEN** `trane_logins_total{result="ok"}` is 4

#### Scenario: Spacing refusal is not blocked
- **WHEN** a sign-in is refused only because the last attempt was 100 seconds ago
- **THEN** `trane_login_blocked` is 0
