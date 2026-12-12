## ADDED Requirements

### Requirement: Schedule write metric
The watchdog SHALL export the counter `trane_schedule_writes_total`, labelled `result` ∈ `applied`, `unchanged`, `conflict`, `rejected`, `refused`, `failed`, `unknown`. It SHALL count each `apply_schedule` and `revert_schedule` call by its result since the process started, and SHALL be exported whether or not agent access is on.

#### Scenario: One applied write
- **WHEN** an apply returns `applied` after the process started
- **THEN** `trane_schedule_writes_total{result="applied"}` is 1 and the other six `result` values are 0

## MODIFIED Requirements

### Requirement: Bounded labels
Metric labels SHALL be limited to `zone`, `kind`, `mode`, `hold`, `state` and `result`, with the values listed in this spec. IDs, serial numbers, snapshot ids and raw API strings SHALL NOT be labels.

#### Scenario: Unknown mode string
- **WHEN** Trane reports a zone mode `EMERGENCY`
- **THEN** the series with `mode="other"` is 1 and no series carries `EMERGENCY`

### Requirement: Logs
The watchdog SHALL write logs as one JSON object per line to stdout, with `ts`, `level`, `logger` and `msg`. It SHALL log every sign-in attempt, poll failures, unknown enum strings, changes between snapshots and every schedule write (`schedule_write`). Logs SHALL NOT contain the password, the MCP token, `polling_path` URLs, request or response payloads, or tracebacks; exception text SHALL be cut to 200 characters. The `mcp` and `uvicorn` loggers SHALL be held at WARNING.

#### Scenario: Read fails with a long body
- **WHEN** a read raises `ValueError` whose message holds a 5 kB response body
- **THEN** the log line names `ValueError` and carries at most 200 characters of the message

#### Scenario: Debug logging in the library
- **WHEN** the library would log a sign-in payload at DEBUG
- **THEN** nothing is written, because the library's loggers are held at WARNING
