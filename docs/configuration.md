# Configuration

[Home](../README.md) · [Operations](operations.md) · [Metrics](metrics.md)

The watchdog reads only environment variables. It checks them all before it
signs in to Trane Home; if anything is wrong it logs one line naming the
variable and exits with code 2. Error messages never include the password,
the collector credential, the MCP token or the ntfy URL.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `TRANE_USERNAME` | yes | | The Trane Home account's email address |
| `TRANE_PASSWORD` | yes | | The Trane Home password |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | yes | | The collector's base URL, e.g. `http://<collector-host>:4318`; metrics go to `/v1/metrics` under it |
| `OTEL_EXPORTER_OTLP_HEADERS` | yes | | `Authorization=Basic <token>`, from `scripts/add-app.sh trane-watchdog` in the observability stack |
| `TRANE_POLL_INTERVAL` | no | `120` | Seconds between reads of the house; a whole number, at least `60` |
| `TRANE_DATA_DIR` | no | `/data` | Where the sign-in ledger (`logins.json`), its fingerprint salt (`login.salt`, mode 600), the library's device id (`nexia.conf`), schedule snapshots (`schedules/`), the schedule audit (`schedule-audit.jsonl`) and the kill switch (`writes-disabled`) are kept |

Agent access ([Agent access](agent-access.md)); all optional:

| Variable | Default | Meaning |
|---|---|---|
| `TRANE_MCP_TOKEN` | unset: nothing listens | Bearer token agents must send; at least 32 characters. Setting it starts the MCP server on port 8787 |
| `TRANE_MCP_ALLOWED_HOSTS` | | Required with the token: comma-separated `host:port` values agents use in their URL, e.g. `192.168.1.74:8787`. Other `Host` headers get HTTP 421 |
| `TRANE_SCHEDULE_WRITE_ZONES` | empty: read-only | Comma-separated zone names agents may write. Needs the token and `TRANE_NTFY_URL` |
| `TRANE_SCHEDULE_HEAT_RANGE` | `60-74` | Heat setpoints agents may use, `<low>-<high>` in whole °F |
| `TRANE_SCHEDULE_COOL_RANGE` | `72-85` | Cool setpoints agents may use; the default covers the owner's Away setpoint of 85 |
| `TRANE_NTFY_URL` | | ntfy topic URL (`http` or `https`) for the notice after each schedule write |

A required value that contains `CHANGE_ME` is treated as unset, so an unedited
Compose template stops with `TRANE_PASSWORD still holds the CHANGE_ME
placeholder` instead of trying to sign in.

Fixed values, not configurable:

- brand `trane` and device name `trane-watchdog` (how the session appears in
  Trane Home);
- sign-in attempts at least 300 seconds apart, and never again with credentials
  Trane rejected;
- for agents: port 8787, at most 6 schedule writes in 24 hours and 30 schedule
  reads an hour, 20 snapshots kept per zone;
- metrics export every 60 seconds, with `service.name=trane-watchdog` and
  `service.instance.id=homelab`.

The OpenTelemetry SDK also honours its other standard `OTEL_*` variables, but
none are needed.
