# telemetry-contract Specification

## Purpose

Defines the metrics and logs the watchdog emits: names, types, labels and
their closed values, when series stop, how they are exported, and what logs
may contain. Grafana dashboards and alert rules depend on this contract.

## Requirements

### Requirement: Zone metrics
The watchdog SHALL export these per-zone gauges, labelled `zone` with the zone's name: `trane_zone_temperature_fahrenheit`, `trane_zone_setpoint_fahrenheit` (also labelled `kind` = `heat` or `cool`), and `trane_zone_calling` (1 when the zone calls for heating or cooling, else 0).

#### Scenario: Three zones
- **WHEN** a fresh snapshot holds zones `Living Room`, `Bedroom` and `Basement`
- **THEN** `trane_zone_temperature_fahrenheit` has 3 series and `trane_zone_setpoint_fahrenheit` has 6

### Requirement: State-set metrics
`trane_zone_mode` (labels `zone`, `mode` ∈ `auto`, `heat`, `cool`, `off`, `other`), `trane_zone_hold` (labels `zone`, `hold` ∈ `schedule`, `hold`, `other`) and `trane_system_state` (label `state` ∈ `heating`, `cooling`, `waiting`, `idle`, `off`, `offline`, `other`) SHALL be exported with one series per value, 1 for the current value and 0 for the rest.

#### Scenario: Zone in heat mode
- **WHEN** the Bedroom's mode is `heat`
- **THEN** `trane_zone_mode{zone="Bedroom",mode="heat"}` is 1 and the four other `mode` values for `Bedroom` are 0

### Requirement: System metrics
The watchdog SHALL export `trane_outdoor_temperature_fahrenheit`, `trane_indoor_humidity_ratio` (0–1) and `trane_compressor_speed_ratio` (0–1) with no labels. A value Trane doesn't report SHALL have no series rather than a made-up value.

#### Scenario: Humidity unavailable
- **WHEN** Trane reports indoor humidity as `--`
- **THEN** `trane_indoor_humidity_ratio` has no series while the other system metrics are exported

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

### Requirement: Stale data stops
When the latest snapshot is older than 3 × `TRANE_POLL_INTERVAL`, or there is none, the zone, state-set and system metrics SHALL have no series. The watchdog health metrics SHALL keep being exported.

#### Scenario: Polls failing for ten minutes
- **WHEN** `TRANE_POLL_INTERVAL` is 120 and the last successful poll was 400 seconds ago
- **THEN** `trane_zone_temperature_fahrenheit` has no series and `trane_poll_last_success_timestamp_seconds` still does

### Requirement: Bounded labels
Metric labels SHALL be limited to `zone`, `kind`, `mode`, `hold`, `state` and `result`, with the values listed in this spec. IDs, serial numbers, snapshot ids and raw API strings SHALL NOT be labels.

#### Scenario: Unknown mode string
- **WHEN** Trane reports a zone mode `EMERGENCY`
- **THEN** the series with `mode="other"` is 1 and no series carries `EMERGENCY`

### Requirement: Names and units
Instrument names SHALL be the final Prometheus names listed in this spec, with the OpenTelemetry unit left empty so the collector path adds no suffix.

#### Scenario: Exported instrument
- **WHEN** the watchdog exports zone temperatures
- **THEN** the instrument is named `trane_zone_temperature_fahrenheit` and its unit is empty

### Requirement: Export
The watchdog SHALL push metrics over OTLP/HTTP (protobuf) to `OTEL_EXPORTER_OTLP_ENDPOINT` with the headers in `OTEL_EXPORTER_OTLP_HEADERS`, every 60 seconds, with cumulative temporality. The resource SHALL carry `service.name=trane-watchdog` and `service.instance.id=homelab`. The watchdog SHALL NOT serve a scrape endpoint or export traces or logs.

#### Scenario: Restart keeps the series identity
- **WHEN** the container restarts
- **THEN** the exported resource still has `service.instance.id=homelab`, so Prometheus's `instance` label doesn't change

### Requirement: Logs
The watchdog SHALL write logs as one JSON object per line to stdout, with `ts`, `level`, `logger` and `msg`. It SHALL log every sign-in attempt, poll failures, unknown enum strings, changes between snapshots and every schedule write (`schedule_write`). Logs SHALL NOT contain the password, the MCP token, `polling_path` URLs, request or response payloads, or tracebacks; exception text SHALL be cut to 200 characters. The `mcp` and `uvicorn` loggers SHALL be held at WARNING.

#### Scenario: Read fails with a long body
- **WHEN** a read raises `ValueError` whose message holds a 5 kB response body
- **THEN** the log line names `ValueError` and carries at most 200 characters of the message

#### Scenario: Debug logging in the library
- **WHEN** the library would log a sign-in payload at DEBUG
- **THEN** nothing is written, because the library's loggers are held at WARNING

### Requirement: Schedule write metric
The watchdog SHALL export the counter `trane_schedule_writes_total`, labelled `result` ∈ `applied`, `unchanged`, `conflict`, `rejected`, `refused`, `failed`, `unknown`. It SHALL count each `apply_schedule` and `revert_schedule` call by its result since the process started, and SHALL be exported whether or not agent access is on.

#### Scenario: One applied write
- **WHEN** an apply returns `applied` after the process started
- **THEN** `trane_schedule_writes_total{result="applied"}` is 1 and the other six `result` values are 0

### Requirement: Grafana files use the contract
Every query in `grafana/trane.json` (the dashboard) and `grafana/trane.yaml` (the alert rules) SHALL name only metrics listed in this spec, SHALL select `job="trane-watchdog"`, and SHALL filter only on `job` and the labels listed in this spec. The test suite SHALL fail otherwise.

#### Scenario: Panel queries a metric the watchdog doesn't export
- **WHEN** a dashboard panel queries `trane_zone_humidity_ratio`
- **THEN** the Grafana test fails and names the metric

#### Scenario: Query without the job
- **WHEN** an alert rule queries `trane_login_blocked` without `job="trane-watchdog"`
- **THEN** the Grafana test fails
