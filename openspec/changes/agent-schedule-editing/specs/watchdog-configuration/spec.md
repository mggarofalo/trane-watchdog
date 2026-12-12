## ADDED Requirements

### Requirement: Agent access settings
`TRANE_MCP_TOKEN` SHALL be optional. When set, it SHALL be at least 32 characters, contain no `CHANGE_ME`, and come with `TRANE_MCP_ALLOWED_HOSTS`, a comma-separated list of `host:port` values. Otherwise the process SHALL exit with code 2 before signing in. The messages SHALL be `TRANE_MCP_TOKEN must be at least 32 characters`, `TRANE_MCP_TOKEN still holds the CHANGE_ME placeholder` and `TRANE_MCP_ALLOWED_HOSTS is required with TRANE_MCP_TOKEN`. No message SHALL contain the token.

#### Scenario: Short token
- **WHEN** `TRANE_MCP_TOKEN` is `abc`
- **THEN** the process exits with code 2, the message names `TRANE_MCP_TOKEN`, and `abc` is not in the output

#### Scenario: Token without hosts
- **WHEN** `TRANE_MCP_TOKEN` is set and `TRANE_MCP_ALLOWED_HOSTS` is unset
- **THEN** the process exits with code 2 with `TRANE_MCP_ALLOWED_HOSTS is required with TRANE_MCP_TOKEN`

### Requirement: Schedule write settings
`TRANE_SCHEDULE_WRITE_ZONES` SHALL be a comma-separated list of zone names, empty by default (no zone writable); when non-empty, `TRANE_MCP_TOKEN` and `TRANE_NTFY_URL` SHALL be set. `TRANE_SCHEDULE_HEAT_RANGE` (default `60-74`) and `TRANE_SCHEDULE_COOL_RANGE` (default `72-85`) SHALL be `<low>-<high>` in whole °F with low ≤ high. `TRANE_NTFY_URL` SHALL be an `http` or `https` URL. A violation SHALL exit with code 2 before sign-in, naming the variable.

#### Scenario: Write list without a notice URL
- **WHEN** `TRANE_SCHEDULE_WRITE_ZONES` is `Basement` and `TRANE_NTFY_URL` is unset
- **THEN** the process exits with code 2 with `TRANE_NTFY_URL is required with TRANE_SCHEDULE_WRITE_ZONES`

#### Scenario: Bad range
- **WHEN** `TRANE_SCHEDULE_HEAT_RANGE` is `74-60`
- **THEN** the process exits with code 2 naming `TRANE_SCHEDULE_HEAT_RANGE`

#### Scenario: Defaults
- **WHEN** only the required settings and `TRANE_MCP_TOKEN` and `TRANE_MCP_ALLOWED_HOSTS` are set
- **THEN** the MCP server listens, no zone is writable, and the ranges are `60-74` and `72-85`

### Requirement: Schedule files in the data directory
Schedule editing SHALL keep its files in `TRANE_DATA_DIR`:
- snapshots in `schedules/<zone-slug>/`;
- the audit in `schedule-audit.jsonl`;
- the kill switch at `writes-disabled`.

#### Scenario: Default paths
- **WHEN** `TRANE_DATA_DIR` is unset
- **THEN** the kill switch is `/data/writes-disabled` and the audit is `/data/schedule-audit.jsonl`
