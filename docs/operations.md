# Operations

[Home](../README.md) · [Configuration](configuration.md) · [Metrics](metrics.md)

## Deploy

On the observability host, create a collector credential and keep the printed
header:

```sh
scripts/add-app.sh trane-watchdog
```

On the host that runs the watchdog:

```sh
mkdir -p ~/docker/trane-watchdog && cd ~/docker/trane-watchdog
# copy compose.yaml from this repository here, then:
chmod 600 compose.yaml            # it will hold the Trane password
mkdir -p data && sudo chown 10001:10001 data
$EDITOR compose.yaml              # replace every CHANGE_ME
docker compose up -d
docker compose logs -f trane-watchdog
```

The container runs as UID 10001. If it can't write `data/logins.json`, it
refuses to sign in and every poll fails with a permission error, so set the
owner before the first start.

A healthy start logs `sign_in`, then `signed_in`, then nothing until something
changes. Within two minutes `trane_zone_temperature_fahrenheit` appears in
Prometheus.

**Don't restart it in a loop.** Each start is a password sign-in, and the
watchdog allows 6 in any 24 hours. Change the config, then `docker compose up
-d` once.

## Grafana files

`grafana/trane.yaml` (alert rules) and `grafana/trane.json` (dashboard) are
written for the observability stack's conventions. Install them as:

- `config/grafana/provisioning/alerting/trane.yaml` (rules in the `Trane` folder);
- `config/grafana/dashboards/Trane/trane.json` (dashboard uid `trane-watchdog`).

| Alert | Fires when | Severity |
|---|---|---|
| Trane Telemetry Missing | no metrics at all for 15 minutes | warning |
| Trane Polls Failing | no successful read for 30 minutes | warning |
| Trane Sign-in Blocked | the password was rejected or the daily budget is spent | warning |
| Trane Thermostat Offline | Trane reports the thermostat not connected for 30 minutes | warning |
| Trane Zone Cold | a zone below 50 °F for 20 minutes | critical |
| Trane Heating Behind | a heat or auto zone more than 3 °F under its heat setpoint for 2 hours | critical |

## First-deploy checks

These can't be tested without the real account, so check them by hand after
the first deploy, and adjust the thresholds or alerts if an answer surprises:

1. **Series names.** In Grafana's Explore, search for `trane_`. Expect exactly
   the names in [Metrics](metrics.md), with no doubled `_total` and no unit
   suffix.
2. **Session lifetime.** Watch `trane_logins_last_24h` and the `sign_in` log
   lines for 48 hours. One sign-in per start is expected; more mean Trane ends
   sessions and the library is signing in again. If that approaches 6 a day,
   raise it before the budget blocks reads.
3. **The phone app.** Check whether the Trane Home app stays signed in while
   the watchdog runs, and whether signing in on the phone makes the watchdog
   sign in again.
4. **Offline.** Turn the thermostat off at its breaker for a few minutes.
   `trane_system_state{state="offline"}` should become 1. If Trane keeps
   serving the old values instead, the Thermostat Offline alert can't work.
5. **ETags.** See whether `trane_polls_total{result="not_modified"}` ever
   increases. Either answer is fine; it shows whether Trane supports cheap
   unchanged reads.

## Troubleshooting

| Symptom | Look for | Do |
|---|---|---|
| Exits at once with code 2 | `config_invalid` | Fix the named variable |
| `trane_login_blocked` is 1 | `sign_in_rejected` | Fix the password, then `docker compose up -d` once |
| `trane_login_blocked` is 1, no rejection | `trane_logins_last_24h` is 6 | Wait for the oldest attempt to age out; find what caused the sign-ins |
| Polls fail with `PermissionError` | `poll_failed` | `sudo chown 10001:10001 data` |
| Polls fail with `UnsupportedHouse` | `poll_failed` | The watchdog supports one thermostat in Fahrenheit only |
| A metric shows `other` | `unknown_value` with the raw string | Add the string to the mapping in `trane_client.py` (an OpenSpec change) |
| No metrics, polls fine | collector 401 in the logs of the OTel exporter | The collector credential was rotated; update the header |
