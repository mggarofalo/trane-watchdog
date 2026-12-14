# Metrics

[Home](../README.md) · [Operations](operations.md) · [Configuration](configuration.md)

The names below are the final Prometheus names: the OpenTelemetry unit is left
empty, so the collector adds no suffix. In Prometheus every series also has
`job="trane-watchdog"` and `instance="homelab"`. The authoritative contract is
`openspec/specs/telemetry-contract/spec.md`; dashboards and alert rules depend
on it, so a change to a name, label or label value is a breaking change.

## The house

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `trane_zone_temperature_fahrenheit` | gauge | `zone` | Zone temperature |
| `trane_zone_setpoint_fahrenheit` | gauge | `zone`, `kind` = `heat` \| `cool` | Zone setpoints |
| `trane_zone_calling` | gauge 0/1 | `zone` | 1 while the zone asks for heating or cooling |
| `trane_zone_mode` | state set | `zone`, `mode` = `auto` \| `heat` \| `cool` \| `off` \| `other` | Zone mode |
| `trane_zone_hold` | state set | `zone`, `hold` = `schedule` \| `hold` \| `other` | Following the schedule, or holding |
| `trane_system_state` | state set | `state` = `heating` \| `cooling` \| `waiting` \| `idle` \| `off` \| `offline` \| `other` | What the system is doing |
| `trane_outdoor_temperature_fahrenheit` | gauge | | Outdoor sensor |
| `trane_indoor_humidity_ratio` | gauge 0–1 | | Indoor relative humidity |
| `trane_compressor_speed_ratio` | gauge 0–1 | | Variable-speed compressor speed |

A **state set** has one series per possible value, 1 for the current one and 0
for the others, so `trane_zone_mode{mode="heat"} == 1` selects the zones in
heat mode. A Trane string the watchdog doesn't know maps to `other`, and the
raw string is logged once at WARN (`"event": "unknown_value"`).

These series **stop** when the last successful read is older than three poll
intervals (6 minutes by default), so Grafana shows a gap rather than a stale
value. A value Trane doesn't report (humidity shown as `--`, for example) has
no series.

## The watchdog

Always exported, even before the first read and while sign-in is blocked.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `trane_poll_last_success_timestamp_seconds` | gauge | | Unix time of the last successful read; the process start time before the first |
| `trane_polls_total` | counter | `result` = `ok` \| `not_modified` \| `error` \| `auth` | Reads by outcome. `not_modified` is an HTTP 304; `auth` means sign-in was refused |
| `trane_login_blocked` | gauge 0/1 | | 1 when Trane rejected the current credentials; they won't be tried again until they change |
| `trane_logins_total` | counter | `result` = `ok` \| `rejected` \| `error` | Sign-in attempts by outcome. `error` means Trane gave no verdict (5xx, timeout). Kept in the ledger, so a restart doesn't reset it |
| `trane_schedule_writes_total` | counter | `result` = `applied` \| `unchanged` \| `conflict` \| `rejected` \| `refused` \| `failed` \| `unknown` | Agent `apply_schedule` and `revert_schedule` calls by result since the process started ([Agent access](agent-access.md)) |

## Logs

JSON, one object per line on stdout, with `ts`, `level`, `logger`, `msg` and an
`event` field on the lines worth searching for:

| `event` | When |
|---|---|
| `start`, `stop` | Process start and shutdown |
| `config_invalid` | Configuration rejected (exit code 2) |
| `sign_in`, `signed_in` | Every sign-in attempt and success |
| `sign_in_rejected` | Trane rejected the credentials; they won't be tried again, even after a restart |
| `ledger_reset` | The sign-in ledger was unreadable and was reset; the next sign-in waits 5 minutes |
| `poll_failed` | A read failed (`result` and a 200-character `error`) |
| `changed` | A system state, zone mode, hold, calling or setpoint change (`field`, `zone`, `old`, `new`) |
| `unknown_value` | A Trane string mapped to `other` (`field`, `raw`) |
| `mcp_listening`, `mcp_failed` | Agent access started, or could not start (polling goes on) |
| `schedule_write` | An agent's apply or revert decided (`tool`, `zone`, `result`, `posted`, `snapshot_id`, `detail`) |
| `audit_failed`, `notice_failed` | The schedule audit line or the ntfy notice could not be written or sent |

Logs never contain the password, the MCP token, Trane's `polling_path` URLs,
request or response bodies, or tracebacks.
