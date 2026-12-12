## Why

The owner's Trane HVAC system (a Trane Link UX360 thermostat with an SC360
controller and three zones) can only be seen through Trane's iOS app, which
shows no history and raises no alerts. A cold house in winter goes unnoticed
until someone feels it. The thermostat has no local API, but the Trane Home
cloud answers the unofficial `nexia` library, and the owner already runs an
OpenTelemetry, Prometheus and Grafana stack that other homelab apps report to.

## What Changes

- New service `trane-watchdog`: one async Python process that signs in to Trane
  Home, reads the house every 120 s (±10 s) with `nexia` 2.13.0, maps what it
  reads to a fixed set of closed enums, and pushes metrics over OTLP/HTTP to the
  owner's collector every 60 s.
- A persisted sign-in ledger (`/data/logins.json`) that refuses a seventh
  sign-in within 24 hours, and a latch that stops signing in for the life of
  the process once Trane rejects the credentials.
- Thirteen metrics (`trane_*`), with zone names and closed enum values as the
  only labels.
- JSON logs on stdout: sign-ins, state transitions, setpoint changes, unknown
  enum strings and poll failures.
- A multi-arch image `ghcr.io/mggarofalo/trane-watchdog` (linux/amd64,
  linux/arm64), built and released the way wan-watchdog's is, and a Compose
  template with `CHANGE_ME` placeholders.
- Draft Grafana alert rules (`grafana/trane.yaml`) and a dashboard
  (`grafana/trane.json`) that the owner installs into the observability stack.
  They follow the `telemetry-contract` spec; they have no spec of their own.

**Sign-in attempts.** This change adds them: one per process start, and one
each time Trane redirects a read to its sign-in page (the library re-signs in
on an HTTP 302). Every attempt goes through the ledger, so there are never more
than 6 in any 24 hours, whatever restarts or redirects happen.

**Thermostat setters.** None. The service imports no `nexia` setter and calls
none (`set_*`, `call_*`, `select_*` on thermostats and zones, automation
`activate`). A test fails the build if one appears.

**Metric names and labels.** All are new; there was no service before. The
names are final Prometheus names and later changes must treat them as a
contract (dashboards and alert rules query them).

**Environment variables.** All new: `TRANE_USERNAME`, `TRANE_PASSWORD`,
`TRANE_POLL_INTERVAL` (default `120`, minimum `60`), `TRANE_DATA_DIR`
(default `/data`), and the standard `OTEL_EXPORTER_OTLP_ENDPOINT` and
`OTEL_EXPORTER_OTLP_HEADERS`, which are required.

### Out of scope

- Any write to the thermostat: setpoints, modes, fan, holds, presets,
  schedules. A later change (`add-control-ui`) may add them.
- A web app or any HTTP endpoint, including `/healthz`.
- Cooling alerts (they wait until spring), duty-cycle panels, and filling the
  enums from logged `other` values (planned after two weeks of data).
- OTLP logs and traces, and a Prometheus scrape endpoint.
- Installing the Grafana files, creating the collector credential, and
  deploying to the homelab. The owner does these.
- Celsius systems and houses with more than one thermostat. Both are counted as
  poll errors rather than guessed at.

## Capabilities

### New Capabilities

- `cloud-polling`: signing in, the sign-in ledger and rejection latch, the poll
  cadence and backoff, poll results, and how a read becomes a snapshot of closed
  enums.
- `telemetry-contract`: metric names, types, labels and label values,
  staleness, resource attributes, export, and logs.
- `watchdog-configuration`: environment variables, defaults and fail-fast
  validation before any sign-in.
- `container-image`: the image's runtime, contents and the Compose template.
- `image-release`: CI checks, multi-arch build, release-tag validation and
  registry tag policy.

### Modified Capabilities

None; this is the first change.

## Impact

- New code under `trane_watchdog/`, tests and scrubbed fixtures under `tests/`,
  `Dockerfile`, `compose.yaml`, `.github/` workflow and `image_tags.py`, docs.
- New dependencies, pinned with hashes in `requirements.lock`: `nexia` 2.13.0,
  `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` 1.46.1, and
  their dependencies (aiohttp, orjson, protobuf, requests).
- External systems: the Trane Home cloud (reads only) and the owner's OTLP
  collector (OTLP/HTTP on port 4318) with its own `trane-watchdog` credential.
