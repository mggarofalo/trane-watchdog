## Why

The owner asked for "a way for agents to modify schedules for me", and was
specific about how: "I want to be able to instruct agents on schedule
changes. I'm not going to have agents running on their own to assess and
modify my schedules." Today the only way to edit a zone schedule is the
Trane Home phone app. The watchdog already holds the one Trane Home session,
so it is the only safe place for a second caller: a separate process would
mean a second sign-in.

## What Changes

- **An MCP server inside the watchdog process.** It uses streamable HTTP
  (stateless, JSON responses) on port 8787 and is reachable from the owner's
  LAN. It requires a bearer token (`TRANE_MCP_TOKEN`). With no token set,
  nothing listens, and the watchdog behaves as it does today.
- **Four tools:** `get_schedule`, `preview_schedule`, `apply_schedule` and
  `revert_schedule`. Agents see a week as day groups with `HH:MM` start times
  and whole-degree setpoints. Only the codec sees Trane's wire format.
- **Apply on the owner's instruction.** An agent previews a change, shows the
  diff to the owner in its conversation, and applies it only when the owner
  asked for that change. The tool descriptions say so. There is no separate
  approval step on a phone. Instead, every write stays inside an envelope:
  - a zone write list (`TRANE_SCHEDULE_WRITE_ZONES`, empty by default, which
    means read-only);
  - setpoint ranges (heat `60-74`, cool `72-85` by default);
  - at most 6 writes in any 24 hours;
  - a kill-switch file (`$TRANE_DATA_DIR/writes-disabled`) that works without
    a restart.

  An ntfy notice goes out after every write.
- **Safety around each write:**
  - optimistic concurrency through `base_version`;
  - a durable snapshot of the old schedule before the POST;
  - a read-back after the write, and never a retry;
  - revert to a snapshot;
  - an append-only audit file.
- **One new metric:** `trane_schedule_writes_total{result}`.
- **The image exposes port 8787.** The Compose template keeps its `ports`
  block commented out until the owner turns agent access on.
- **New dependencies:** `mcp` 2.3.0 and `uvicorn` 0.56.0.

**Trane Home endpoints written.** One: each zone's
`set_active_schedule` action (POST). Reads add each zone's
`get_active_schedule` action (POST `{}`), and GETs of the `polling_path` it
returns. All of these go only to `https://www.tranehome.com` or
`https://www.mynexia.com`.

**Sign-in attempts.** No new sign-in paths. Schedule requests never sign in.
They don't follow the library's redirect-to-sign-in path: a schedule request
that gets HTTP 302 ends as `refused`, and the poller's next read signs in
through the guard as it does today. When the guard is latched, schedule
tools return `refused` without contacting Trane.

**Thermostat setters.** No `nexia` setter (`set_*`, `call_*`, `select_*`,
`activate`) is called. The change writes the zone schedule through the raw
`set_active_schedule` endpoint above. Hold, resume, mode and fan stay out of
reach.

**Metric names and labels.** One new counter, `trane_schedule_writes_total`,
with label `result` = `applied`, `unchanged`, `conflict`, `rejected`,
`refused`, `failed`, `unknown`. No existing metric changes.

**Environment variables.** New, all optional:
- `TRANE_MCP_TOKEN`
- `TRANE_MCP_ALLOWED_HOSTS`
- `TRANE_SCHEDULE_WRITE_ZONES`
- `TRANE_SCHEDULE_HEAT_RANGE` (default `60-74`)
- `TRANE_SCHEDULE_COOL_RANGE` (default `72-85`)
- `TRANE_NTFY_URL`

No existing variable changes.

### Out of scope

- Hold, resume, mode and fan. The library's hold is permanent, and resuming
  would override a deliberate setting made at the wall.
- Phone approval of each write. The owner's model is "apply on my
  instruction".
- Agents acting on their own initiative, schedules or triggers. The watchdog
  only answers tool calls.
- A web app, history browsing, and a forced poll after a write.
- Publishing the MCP endpoint beyond the LAN (no reverse proxy, no
  Cloudflare).

## Capabilities

### New Capabilities

- `schedule-editing`: covers
  - the schedule shape and codec;
  - validation and the envelope;
  - the apply lifecycle: conflict, snapshot, write, read-back;
  - revert, limits, the kill switch, audit and notices.
- `agent-access`: the MCP transport, bearer authentication, Host checks, and
  the four tools with their descriptions.

### Modified Capabilities

- `cloud-polling`: "Read-only access" now permits the one schedule endpoint,
  and cloud requests are serialized.
- `watchdog-configuration`: the new variables and their validation.
- `telemetry-contract`: the schedule write counter and its labels; quiet
  `mcp` and `uvicorn` loggers.
- `container-image`: the image exposes 8787; the Compose template publishes
  no port until the owner enables agent access.

## Impact

- **Code:**
  - new `schedule.py`, `schedule_client.py`, `schedule_store.py`,
    `schedule_service.py`, `notify.py` and `mcp_server.py`;
  - changes to `trane_client.py`, `config.py`, `telemetry.py`, `logs.py` and
    `__main__.py`.
- **Elsewhere:**
  - `Dockerfile` and `compose.yaml`;
  - `pyproject.toml` and both lock files (about 25 new packages);
  - the docs;
  - a manual live-test script for the owner.
