## Context

See proposal.md for why. The build spec this design follows is the synthesis
of two independent design reviews made before the repository existed. Facts it
rests on, checked by reading `nexia` 2.13.0:

- `NexiaHome.login()` posts the password every time. `state_file` holds only a
  device UUID, so every process start is a password sign-in.
- Any GET, POST or PUT that gets an HTTP 302 calls `self.login()` and retries,
  with no bound. The library's own `MAX_LOGIN_ATTEMPTS` counter never sees a
  4xx sign-in, because `raise_for_status()` raises first.
- `update()` sends `If-None-Match` and returns `None` both on HTTP 304 and when
  not signed in (`mobile_id` unset). GET failures raise
  `aiohttp.ClientResponseError` with `.status`.
- `update_from_json()` loads a house document without any network call, which
  is how the tests feed fixtures in.
- OpenTelemetry SDK 1.46.1 drops an observable gauge from the export when its
  callback yields nothing, and generates a random `service.instance.id` per
  process unless one is set.

## Goals / Non-Goals

**Goals:**

- One process is the only holder of the Trane session, and no code path can
  sign in without passing the ledger.
- Every Trane-specific string is mapped to a closed enum at one boundary, so
  labels stay bounded and the rest of the code never sees raw API strings.
- Each module can be tested alone with no network.

**Non-Goals:**

- Hiding the `nexia` library behind a general "HVAC provider" interface. There
  is one provider; the boundary is the snapshot, not an abstraction layer.
- Making the service restart-proof against config errors. It exits on bad
  config before signing in, and never exits after that.

## Decisions

### Modules and what owns what

| Module | Owns | Imports |
|---|---|---|
| `config.py` | Reading and validating the environment | stdlib |
| `snapshot.py` | The frozen `Snapshot`/`ZoneSnapshot` and the closed enums (`ZoneMode`, `Hold`, `SystemState`), plus the diff used for change logs | stdlib |
| `trane_client.py` | The only importer of `nexia`: the guarded `NexiaHome` subclass, sign-in error classification, and mapping a read to a `Snapshot` | `nexia`, `aiohttp` |
| `login_guard.py` | The persisted ledger and the rejection latch | stdlib |
| `poller.py` | The loop, delays, poll results and counts, the latest snapshot and its fetch time, change logging | stdlib |
| `telemetry.py` | The only importer of OpenTelemetry: the meter provider, exporter and every instrument | `opentelemetry` |
| `logs.py` | The JSON log format and the quiet levels for library loggers | stdlib |
| `__main__.py` | Wiring and signal handling | all of the above |

The poller keeps plain counters and the latest snapshot; telemetry reads them
from observable callbacks. So the poller has no OpenTelemetry dependency and
telemetry never triggers a poll. Alternative considered: synchronous
instruments updated by the poller. Rejected because a synchronous gauge keeps
re-exporting its last value after the data goes stale, which defeats the
staleness rule.

### Guarding sign-ins by overriding `login()`

`GuardedNexiaHome` overrides `login()`: it asks the guard first (which appends
and fsyncs a timestamp, or refuses), logs the attempt, calls the library's
`login()`, and classifies failures. Because the library's 302 handler calls
`self.login()`, the redirect path goes through the same guard. Alternative
considered: an aiohttp `TraceConfig` watching sign-in URLs. Rejected: it can
observe but not refuse, and it depends on URL strings.

A ledger file that can't be read or parsed is rewritten as full (6 entries
stamped now). That blocks sign-in for 24 hours and then heals, rather than
either signing in freely or blocking forever.

### Classifying sign-in failures

`LoginFailedException`, `ValueError` and a 4xx `ClientResponseError` raised
while signing in are treated as rejected credentials and latch. 5xx responses,
timeouts and connection errors are transient. Trane's real status for a bad
password is unknown, so anything that isn't clearly the server's fault latches.
A 429 from sign-in therefore latches too, which errs toward fewer sign-ins.

### Closed enums

| Raw value from `nexia` | Enum |
|---|---|
| `get_system_status()`: `Heating`, `Cooling`, `Waiting...`, `System Idle`, `System Off`, `NOT CONNECTED` (any case) | `heating`, `cooling`, `waiting`, `idle`, `off`, `offline` |
| `zone.get_current_mode()`: `AUTO`, `HEAT`, `COOL`, `OFF` | `auto`, `heat`, `cool`, `off` |
| `zone.is_in_permanent_hold()` true | `hold` |
| otherwise, `get_setpoint_status()` containing `schedule` (any case) | `schedule` |

Anything else maps to `other` and is logged once per process at WARN with the
raw string, so the two-week enum pass can find it.

### Delays

Normal delay is `TRANE_POLL_INTERVAL` with ±10 s uniform jitter. After the nth
consecutive failed poll (result `error` or `auth`), the delay is
`min(TRANE_POLL_INTERVAL × 2^(n-1), 1800)` ±10 s. One successful poll resets it.

### Logging

JSON lines on stdout. The `nexia` and `aiohttp` loggers are held at WARNING
because `nexia` logs request payloads, including the password, at DEBUG.
Exceptions are logged as `Type: message` cut to 200 characters, never with a
traceback, because `nexia` puts response bodies in exception messages.

## Risks / Trade-offs

- [Trane changes or blocks the unofficial API] → polls fail, the
  `trane-polls-failing` alert fires within 30 minutes, and the backoff keeps
  the load low.
- [Six sign-ins a day is too few if sessions are short] → `trane_logins_last_24h`
  and the sign-in log show it. The owner's first-deploy checks measure session
  lifetime before anything relies on it.
- [The service's session signs the phone app out, or the reverse] → unknown;
  one of the owner's first-deploy checks.
- [The cloud serves stale values when the thermostat is offline] → the
  `offline` state only works if Trane reports `NOT CONNECTED`; also a
  first-deploy check.
- [Prometheus renames the metrics on OTLP ingest] → the names were chosen to be
  stable under the default suffix translation (empty unit, counter already ends
  in `_total`); the owner reads the series names back after the first deploy.

## Migration Plan

New service; nothing to migrate. The owner creates a collector credential with
`scripts/add-app.sh trane-watchdog`, copies `compose.yaml` to
`~/docker/trane-watchdog/` on the homelab with real values (mode 600), starts it
once, and installs the Grafana files. Rollback is `docker compose down`; the
only state is `./data`.

## Open Questions

- Whether Trane returns ETags (and so `not_modified` ever appears). Either way
  the behaviour is specified.
- The compressor speed range beyond the library's 0–1 docstring.
