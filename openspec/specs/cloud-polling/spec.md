# cloud-polling Specification

## Purpose

Defines how the watchdog signs in to Trane Home and reads the house: the
sign-in budget and rejection latch, the poll cadence and backoff, how each poll
is classified, and how what Trane returns becomes a snapshot of closed values.

## Requirements

### Requirement: Read-only access
The watchdog SHALL only read from Trane Home. It SHALL NOT call any `nexia` method that changes the thermostat, a zone or an automation (`set_*`, `call_*`, `select_*`, `activate`), and the test suite SHALL fail if the watchdog's code references one.

#### Scenario: A setter appears in the code
- **WHEN** a module in the watchdog package calls `zone.set_heat_cool_temp(...)`
- **THEN** the read-only test fails and names the method

### Requirement: Every sign-in passes the ledger
Before every sign-in attempt, including one the library starts after an HTTP 302, the watchdog SHALL append the attempt time to `$TRANE_DATA_DIR/logins.json` and fsync it. If the write fails, it SHALL NOT sign in.

#### Scenario: Process start
- **WHEN** the watchdog starts with valid configuration and an empty ledger
- **THEN** the ledger holds one timestamp before the sign-in request is sent

#### Scenario: Redirect to sign-in during a read
- **WHEN** a read of the house gets HTTP 302 and the library signs in again
- **THEN** that sign-in is recorded in the ledger like any other

#### Scenario: Data directory not writable
- **WHEN** `logins.json` can't be written
- **THEN** no sign-in request is sent and the poll result is `error`

### Requirement: Sign-in budget
The watchdog SHALL refuse to sign in when the ledger already holds 6 attempts from the last 24 hours. A refused sign-in sends no request and makes the poll result `auth`. A ledger that can't be read or parsed SHALL be replaced by one holding 6 attempts stamped now.

#### Scenario: Seventh sign-in in a day
- **WHEN** the ledger holds 6 attempts from the last 24 hours and a sign-in is needed
- **THEN** no sign-in request is sent, the poll result is `auth`, and `trane_login_blocked` is 1

#### Scenario: Budget frees up
- **WHEN** the oldest of 6 attempts becomes more than 24 hours old
- **THEN** the next poll may sign in again

#### Scenario: Corrupt ledger
- **WHEN** `logins.json` holds `not json`
- **THEN** the ledger is rewritten with 6 attempts stamped now, and sign-in is refused for 24 hours

### Requirement: Rejected credentials latch
When a sign-in fails with `LoginFailedException`, `ValueError` or an HTTP 4xx, the watchdog SHALL stop signing in until the process restarts, set `trane_login_blocked` to 1, and count each later poll as `auth` without contacting Trane. An HTTP 5xx, a timeout or a connection error SHALL NOT latch.

#### Scenario: Wrong password
- **WHEN** the sign-in returns HTTP 401
- **THEN** the watchdog logs the rejection, makes no further sign-in attempt, and keeps running and exporting metrics

#### Scenario: Trane is down
- **WHEN** the sign-in returns HTTP 503
- **THEN** the poll result is `error` and the next poll may sign in again after the backoff delay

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
Each poll SHALL have exactly one result: `ok` when the read returned a house document, `not_modified` when Trane answered HTTP 304, `auth` when sign-in was refused by the budget or the latch, and `error` for anything else. A poll SHALL only count as successful (`ok` or `not_modified`) if the session is signed in after the read. A successful poll SHALL refresh the snapshot and its fetch time.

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
