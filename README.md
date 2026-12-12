# trane-watchdog

A monitor for a Trane HVAC system. It reads the house from the Trane Home
cloud every two minutes and pushes metrics over OpenTelemetry to a Prometheus
and Grafana stack, where dashboards show zone temperatures, setpoints and what
the system is doing, and alerts fire when a zone gets cold or the heating
falls behind.

Optionally, it also lets the owner's Claude Code agents read and edit zone
schedules over MCP, on the owner's instruction and inside limits the owner
sets ([Agent access](docs/agent-access.md)). With that off, which is the
default, it never changes anything on the thermostat.

```
Trane thermostat ──► Trane Home cloud ◄── trane-watchdog ──OTLP/HTTP──► collector ──► Prometheus ──► Grafana
                        (unofficial API,     (one process,  ◄──MCP/HTTP── owner's agents (optional)
                         via `nexia`)         one session)
```

The thermostat has no local API, so everything goes through Trane's cloud,
using the unofficial [`nexia`](https://github.com/bdraco/nexia) library. The
API can change without notice.

**Account safety.** Failed sign-ins can lock a Trane Home account, so the
watchdog never retries credentials Trane has rejected, even across restarts:
it keeps a salted fingerprint of them in `/data/logins.json`, and only changed
credentials get another attempt. Successful sign-ins aren't capped, but every
start is one, so attempts are spaced at least 5 minutes apart and an alert
fires above 24 in a day.

## Documentation

| Page | What it covers |
|---|---|
| [Operations](docs/operations.md) | Deploying with Compose, the data directory, Grafana files, first-deploy checks, troubleshooting |
| [Configuration](docs/configuration.md) | Environment variables |
| [Agent access](docs/agent-access.md) | Letting your agents read and edit zone schedules: tools, guard rails, setup, undo |
| [Metrics](docs/metrics.md) | Every metric, its labels and when it stops |
| [Development](docs/development.md) | Tests, image tags, cutting a release |

Agents: see [AGENTS.md](AGENTS.md).
