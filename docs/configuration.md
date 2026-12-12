# Configuration

[Home](../README.md) · [Operations](operations.md) · [Metrics](metrics.md)

The watchdog reads only environment variables. It checks them all before it
signs in to Trane Home; if anything is wrong it logs one line naming the
variable and exits with code 2. Error messages never include the password or
the collector credential.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `TRANE_USERNAME` | yes | | The Trane Home account's email address |
| `TRANE_PASSWORD` | yes | | The Trane Home password |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | yes | | The collector's base URL, e.g. `http://<collector-host>:4318`; metrics go to `/v1/metrics` under it |
| `OTEL_EXPORTER_OTLP_HEADERS` | yes | | `Authorization=Basic <token>`, from `scripts/add-app.sh trane-watchdog` in the observability stack |
| `TRANE_POLL_INTERVAL` | no | `120` | Seconds between reads of the house; a whole number, at least `60` |
| `TRANE_DATA_DIR` | no | `/data` | Where the sign-in ledger (`logins.json`), its fingerprint salt (`login.salt`, mode 600) and the library's device id (`nexia.conf`) are kept |

A required value that contains `CHANGE_ME` is treated as unset, so an unedited
Compose template stops with `TRANE_PASSWORD still holds the CHANGE_ME
placeholder` instead of trying to sign in.

Fixed values, not configurable:

- brand `trane` and device name `trane-watchdog` (how the session appears in
  Trane Home);
- sign-in attempts at least 300 seconds apart, and never again with credentials
  Trane rejected;
- metrics export every 60 seconds, with `service.name=trane-watchdog` and
  `service.instance.id=homelab`.

The OpenTelemetry SDK also honours its other standard `OTEL_*` variables, but
none are needed.
