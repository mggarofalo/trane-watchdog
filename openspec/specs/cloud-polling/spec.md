# cloud-polling Specification

## Purpose

Defines how the watchdog signs in to Trane Home and reads the house: sign-in
spacing and the persistent rejection latch, the poll cadence and backoff, how each poll
is classified, and how what Trane returns becomes a snapshot of closed values.

## Requirements

### Requirement: Read-only access
The watchdog SHALL NOT call any `nexia` method that changes the thermostat, a zone or an automation (`set_*`, `call_*`, `select_*`, `activate`), and the test suite SHALL fail if the watchdog's code references one. The only write to Trane Home SHALL be a POST of a zone's weekly schedule to that zone's `set_active_schedule` action, made by schedule editing. `nexia`'s request helpers and session SHALL be used only in `trane_client.py`.

#### Scenario: A setter appears in the code
- **WHEN** a module in the watchdog package calls `zone.set_heat_cool_temp(...)`
- **THEN** the read-only test fails and names the method

#### Scenario: Request helper outside the Trane client
- **WHEN** a module other than `trane_client.py` references `post_url` or `_get_url`
- **THEN** the read-only test fails and names the module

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

### Requirement: Poll cadence
The watchdog SHALL read the house every `TRANE_POLL_INTERVAL` seconds (default 120) plus a uniform jitter between -10 and +10 seconds, starting immediately after start-up.

#### Scenario: Default cadence
- **WHEN** polls succeed with `TRANE_POLL_INTERVAL` unset
- **THEN** each poll starts between 110 and 130 seconds after the previous one

### Requirement: Failure backoff
After the nth consecutive poll with result `error` or `auth`, the watchdog SHALL wait `min(TRANE_POLL_INTERVAL × 2^(n-1), 1800)` seconds plus the ±10 s jitter. One poll with result `ok` or `not_modified` SHALL reset the count.

#### Scenario: Repeated failures
- **WHEN** polls keep failing with `TRANE_POLL_INTERVAL` at 120
- **THEN** the delays are about 120, 240, 480, 960, 1800, 1800 seconds

#### Scenario: Recovery
- **WHEN** a poll succeeds after three failures
- **THEN** the next delay is about 120 seconds

### Requirement: Poll results
Each poll SHALL have exactly one result: `ok` when the read returned a house document, `not_modified` when Trane answered HTTP 304, `auth` when sign-in was refused by the spacing or the latch, and `error` for anything else. A poll SHALL only count as successful (`ok` or `not_modified`) if the session is signed in after the read. A successful poll SHALL refresh the snapshot and its fetch time.

#### Scenario: Unchanged house
- **WHEN** Trane answers the read with HTTP 304
- **THEN** the result is `not_modified` and the snapshot's fetch time is refreshed

#### Scenario: Read fails
- **WHEN** the read raises HTTP 500
- **THEN** the result is `error` and the previous snapshot and fetch time are kept

### Requirement: The watchdog never exits on a poll failure
After configuration is validated, no failure of a poll, of the ledger or of the mapping SHALL stop the process. Only SIGTERM or SIGINT SHALL end it.

#### Scenario: Unexpected exception
- **WHEN** mapping the house raises `KeyError`
- **THEN** the result is `error`, the error is logged, and the next poll is scheduled

### Requirement: One thermostat in Fahrenheit
The watchdog SHALL count a poll as `error` when the house has no thermostat, more than one thermostat, or a thermostat whose unit is not `F`.

#### Scenario: Celsius
- **WHEN** the thermostat reports unit `C`
- **THEN** the poll result is `error` and the log says the unit is unsupported

### Requirement: Snapshot of closed values
Each successful poll SHALL produce a snapshot of the system state, outdoor temperature, indoor humidity (0–1), compressor speed (0–1) and, per zone, its name, temperature, heat and cool setpoints, mode, hold and whether it is calling. Mode, hold and system state SHALL be closed sets; any other raw value SHALL map to `other` and be logged once per process at WARN with the raw string.

#### Scenario: Owner's idle system
- **WHEN** Trane reports status `System Idle`, zone modes `AUTO` and `HEAT`, zone status `idle` and setpoint status `Run Schedule`
- **THEN** the system state is `idle`, the modes are `auto` and `heat`, the hold is `schedule`, and no zone is calling

#### Scenario: Thermostat offline
- **WHEN** Trane reports status `NOT CONNECTED`
- **THEN** the system state is `offline`

#### Scenario: Unknown status
- **WHEN** Trane reports status `Defrosting` on two polls in a row
- **THEN** the system state is `other` and one WARN log line carries `Defrosting`

#### Scenario: Permanent hold
- **WHEN** a zone's run mode is `hold` (setpoint status `Hold Temp`)
- **THEN** the zone's hold is `hold`

### Requirement: Change logging
The watchdog SHALL log one line at INFO for each change between consecutive snapshots in system state, and per zone in mode, hold, calling, and heat or cool setpoint, naming the zone and the old and new values.

#### Scenario: Setpoint raised
- **WHEN** the Bedroom heat setpoint goes from 66 to 68 between two polls
- **THEN** one log line records zone `Bedroom`, `heat`, 66 and 68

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

### Requirement: One cloud conversation at a time
Every read of the house and every schedule job SHALL hold the same lock for its whole duration. A schedule job is a schedule read, or an apply or revert from its re-read through its read-back. Two requests to Trane Home SHALL never be in flight at once.

#### Scenario: Poll during an apply
- **WHEN** the poll timer fires while an apply is waiting for its `polling_path`
- **THEN** the poll's read starts only after the apply has finished
