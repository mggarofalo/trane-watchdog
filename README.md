# trane-watchdog

A read-only monitor for a Trane HVAC system. It reads the house from the Trane
Home cloud every two minutes and pushes metrics over OpenTelemetry to a
Prometheus and Grafana stack, where dashboards show zone temperatures,
setpoints and what the system is doing, and alerts fire when a zone gets cold
or the heating falls behind.

It never changes anything on the thermostat.

```
Trane thermostat ──► Trane Home cloud ◄── trane-watchdog ──OTLP/HTTP──► collector ──► Prometheus ──► Grafana
                        (unofficial API,     (one process,
                         via `nexia`)         reads only)
```

The thermostat has no local API, so everything goes through Trane's cloud,
using the unofficial [`nexia`](https://github.com/bdraco/nexia) library. The
API can change without notice.

**Account safety.** Every start of the watchdog is a password sign-in, and
repeated sign-ins can lock a Trane Home account. The watchdog records every
attempt in `/data/logins.json` and refuses a seventh within 24 hours. If Trane
rejects the password, it stops signing in until it is restarted. Don't run it
in a restart loop.

## Documentation

| Page | What it covers |
|---|---|
| [Operations](docs/operations.md) | Deploying with Compose, the data directory, Grafana files, first-deploy checks, troubleshooting |
| [Configuration](docs/configuration.md) | Environment variables |
| [Metrics](docs/metrics.md) | Every metric, its labels and when it stops |
| [Development](docs/development.md) | Tests, image tags, cutting a release |

Agents: see [AGENTS.md](AGENTS.md).
