# watchdog-configuration Specification

## Purpose

Defines the environment variables the watchdog reads, their defaults and
limits, and the validation that stops the process before it signs in to
Trane Home when the configuration is incomplete.

## Requirements

### Requirement: Required settings
The watchdog SHALL require `TRANE_USERNAME`, `TRANE_PASSWORD`, `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_HEADERS`. A missing or empty one SHALL stop the process with exit code 2 and the message `<NAME> is required`.

#### Scenario: No configuration
- **WHEN** the image runs with no environment variables
- **THEN** it prints `TRANE_USERNAME is required` and exits with code 2

### Requirement: Placeholders are rejected
A required setting whose value contains `CHANGE_ME` SHALL stop the process with exit code 2 and the message `<NAME> still holds the CHANGE_ME placeholder`.

#### Scenario: Unedited template
- **WHEN** the Compose template starts with `TRANE_PASSWORD: CHANGE_ME`
- **THEN** the process exits with code 2 naming `TRANE_PASSWORD`, and no sign-in is attempted

### Requirement: Poll interval
`TRANE_POLL_INTERVAL` SHALL default to `120` seconds. A value that is not a whole number, or is below `60`, SHALL stop the process with exit code 2 and the message `TRANE_POLL_INTERVAL must be a whole number of seconds, at least 60`.

#### Scenario: Interval too short
- **WHEN** `TRANE_POLL_INTERVAL` is `30`
- **THEN** the process exits with code 2 before signing in

#### Scenario: Interval set
- **WHEN** `TRANE_POLL_INTERVAL` is `300`
- **THEN** polls run about every 300 seconds

### Requirement: Data directory
`TRANE_DATA_DIR` SHALL default to `/data`. The sign-in ledger SHALL be `logins.json`, the credential fingerprint salt `login.salt` and the library's device state `nexia.conf` in that directory, and the watchdog SHALL sign in with brand `trane` and device name `trane-watchdog`.

#### Scenario: Default paths
- **WHEN** `TRANE_DATA_DIR` is unset
- **THEN** the ledger is `/data/logins.json`, the salt is `/data/login.salt` and the device state is `/data/nexia.conf`

### Requirement: Validation before sign-in
All configuration SHALL be validated before the first sign-in attempt, and the error message SHALL never contain the value of `TRANE_PASSWORD` or `OTEL_EXPORTER_OTLP_HEADERS`.

#### Scenario: Two problems
- **WHEN** `TRANE_USERNAME` is set and `TRANE_PASSWORD` is missing
- **THEN** the process exits with code 2 and the ledger is not written
