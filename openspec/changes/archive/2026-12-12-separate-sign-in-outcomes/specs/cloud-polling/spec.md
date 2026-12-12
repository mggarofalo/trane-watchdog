## MODIFIED Requirements

### Requirement: Every sign-in passes the ledger
Before every sign-in attempt, including one the library starts after an HTTP 302, the watchdog SHALL append `{"t": <now>, "result": "pending"}` to `$TRANE_DATA_DIR/logins.json` and fsync it, then record the outcome as `ok`, `rejected` or `error`. If the write fails, it SHALL NOT sign in.

#### Scenario: Process start
- **WHEN** the watchdog starts with valid configuration and an empty ledger
- **THEN** the ledger holds one `pending` attempt before the sign-in request is sent, and `ok` after Trane accepts it

#### Scenario: Redirect to sign-in during a read
- **WHEN** a read of the house gets HTTP 302 and the library signs in again
- **THEN** that sign-in is recorded in the ledger like any other

#### Scenario: Data directory not writable
- **WHEN** `logins.json` can't be written
- **THEN** no sign-in request is sent and the poll result is `error`

### Requirement: Rejected credentials latch
When a sign-in fails with `LoginFailedException`, `ValueError` or an HTTP 4xx, the watchdog SHALL store a fingerprint of the credentials in the ledger and SHALL NOT sign in with those credentials again, across restarts. Polls SHALL then be `auth` without contacting Trane and `trane_login_blocked` SHALL be 1. HTTP 5xx, timeouts and connection errors SHALL NOT latch.

#### Scenario: Wrong password
- **WHEN** the sign-in returns HTTP 401
- **THEN** the watchdog logs the rejection, makes no further sign-in attempt, and keeps running and exporting metrics

#### Scenario: Restart with the same password
- **WHEN** the container restarts after a rejection without its credentials changing
- **THEN** no sign-in request is sent and `trane_login_blocked` is 1

#### Scenario: Password fixed
- **WHEN** the container restarts with a different `TRANE_PASSWORD` after a rejection
- **THEN** it signs in once; on success the latch is cleared, and on another rejection the new credentials are latched instead

#### Scenario: Trane is down
- **WHEN** the sign-in returns HTTP 503
- **THEN** the attempt is recorded as `error`, the poll result is `error`, and the next poll may sign in again after the backoff delay and the spacing

### Requirement: Poll results
Each poll SHALL have exactly one result: `ok` when the read returned a house document, `not_modified` when Trane answered HTTP 304, `auth` when sign-in was refused by the spacing or the latch, and `error` for anything else. A poll SHALL only count as successful (`ok` or `not_modified`) if the session is signed in after the read. A successful poll SHALL refresh the snapshot and its fetch time.

#### Scenario: Unchanged house
- **WHEN** Trane answers the read with HTTP 304
- **THEN** the result is `not_modified` and the snapshot's fetch time is refreshed

#### Scenario: Read fails
- **WHEN** the read raises HTTP 500
- **THEN** the result is `error` and the previous snapshot and fetch time are kept

## ADDED Requirements

### Requirement: Sign-in spacing
The watchdog SHALL refuse to sign in less than 300 seconds after the previous attempt in the ledger, whatever its outcome and across restarts, without sending a request; the poll result is `auth`. There SHALL be no daily cap on successful sign-ins.

#### Scenario: Restart loop
- **WHEN** the container signs in, crashes and restarts 30 seconds later
- **THEN** the new process sends no sign-in request until 300 seconds after the first attempt

#### Scenario: Many successful sign-ins
- **WHEN** 30 sign-ins have succeeded in the last 24 hours, each more than 300 seconds apart
- **THEN** the next sign-in is still allowed

### Requirement: Credential fingerprint
The fingerprint SHALL be HMAC-SHA256 over the username, a NUL byte and the password, keyed with 32 random bytes from `$TRANE_DATA_DIR/login.salt`, which is created once with mode 600. The password, the fingerprint inputs and the salt SHALL NOT be logged.

#### Scenario: First start
- **WHEN** the watchdog first signs in with an empty data directory
- **THEN** `login.salt` exists with mode 600 and 32 bytes, and no log line contains the password

### Requirement: Unreadable ledger
A ledger that can't be read or parsed SHALL be replaced by one holding a single `pending` attempt stamped now, so the next sign-in waits 300 seconds, and the reset SHALL be logged at ERROR.

#### Scenario: Corrupt ledger
- **WHEN** `logins.json` holds `not json`
- **THEN** it is rewritten, `ledger_reset` is logged, and no sign-in happens for 300 seconds

## REMOVED Requirements

### Requirement: Sign-in budget
**Reason**: Capping all attempts at 6 per 24 hours treated successful sign-ins like failed ones. Lockout risk comes from rejected credentials, now latched persistently; successful sign-ins only need loop protection.
**Migration**: Replaced by "Sign-in spacing" and the persistent "Rejected credentials latch". Nothing was deployed, so no ledger migration is needed.
