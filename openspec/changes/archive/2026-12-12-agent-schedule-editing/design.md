## Context

Phase 1 is a single async process: it owns the one Trane Home session, polls
every 120 s, and pushes OTLP metrics. Since the lock refactor,
`TraneClient` serialises cloud access behind one `asyncio.Lock`. Trane's
schedule endpoints were found and tried live on 2026-12-12.

- **Read:** POST `{}` to a zone's `get_active_schedule`. It returns
  `result.polling_path`. GET that path: first a `null` body, then
  `{"status":"success","options":{"temperature_scale":"f","days":[…]}}`.
- **Write:** POST the same `{temperature_scale, days}` object to
  `set_active_schedule`. The polling path then gives
  `{"status":"success","options":{"message":"Schedule saved successfully."}}`.

Only an unchanged write of the Basement schedule has been tested. The
recorded polling host is `www.mynexia.com`, while the library's root is
`www.tranehome.com`.

The approval model is the orchestrator's choice, based on the owner's words
"I want to be able to instruct agents on schedule changes". The agent shows
the preview diff in its conversation and applies only what the owner asked
for. The envelope, the kill switch, revert and the ntfy notices remain as
guard rails.

## Goals / Non-Goals

**Goals:**
- An agent the owner instructs can read, preview, apply and revert a zone's
  weekly schedule.
- Nothing new can sign in.
- Every write is bounded, recorded and reversible.

**Non-Goals:**
- Hold, resume, mode and fan.
- Phone approval.
- Autonomous agents.
- Publishing the endpoint beyond the LAN.

## Decisions

**Modules, one job each.**

| Module | Owns |
|---|---|
| `schedule.py` | Pure domain: the agent shape (`Week`, day groups, `HH:MM`), the codec to and from the wire, `version`, validation with every error listed, the diff. No I/O. |
| `trane_client.py` | Still the only `nexia` importer. Adds `TraneClient.cloud()`, an async context manager that holds the cloud lock and yields `CloudRequests`: each zone's schedule endpoints and device limits from the zone JSON, plus `post_json`/`get_json` with the host allow-list, no redirects and no sign-in. |
| `schedule_client.py` | POST-and-poll on top of `CloudRequests`: read a zone's wire schedule and write one. It polls every 3 s, for at most 45 s, and treats a `null` body as "not yet". |
| `schedule_store.py` | Files under `$TRANE_DATA_DIR`: snapshots (`schedules/<zone-slug>/<id>.json`, fsynced, 20 kept per zone) and the audit (`schedule-audit.jsonl`). It also counts writes in the last 24 h. |
| `schedule_service.py` | Policy: the zone write list, the envelope, the kill switch, rate limits, the offline check, conflict and unchanged, the snapshot before the POST, the read-back, revert, audit, notices and result counts. |
| `notify.py` | One ntfy POST, on its own aiohttp session, never the Trane one. |
| `mcp_server.py` | The `MCPServer` with four tools, bearer middleware and Host checks, and the uvicorn server without its signal handlers. |
| `config.py` | The new variables, validated fail-fast before sign-in. |
| `telemetry.py` | `trane_schedule_writes_total{result}`, read from the service's counts. |
| `__main__.py` | Wiring. SIGTERM and SIGINT stop the poller and uvicorn. |

**Schedule requests bypass the library's request helpers.** `post_url` and
`_get_url` sign in again after a 302, and aiohttp follows a POST redirect
while carrying `X-ApiKey`. `CloudRequests` therefore calls the library's
aiohttp session directly, with the library's API-key headers and
`allow_redirects=False`. A 302 raises `SessionExpired`, which becomes
`refused`. The poller's next read signs in through the guard, as before.
This is the only way to guarantee "no new sign-in paths".

**One lock hold per job.** `apply` holds the cloud lock from the re-read
through the read-back. The poller waits, for at most about 135 s (three
45 s phases), which is well inside the 360 s staleness window.

**Version.** `sha256:` followed by the hex SHA-256 of the canonical wire JSON
(`sort_keys`, compact separators) of `{temperature_scale, days}`. The agent
echoes it back as `base_version`.

**Agent shape.** `groups` is a list of `{days: ["MON", …], periods:
[{name, start: "HH:MM", heat, cool}]}`. On input, every day of SUN..SAT must
appear exactly once. On output, identical days are merged into one group,
in SUN..SAT order of each group's first day.

A wire key the codec doesn't know (in the options, a day, a period or a
value) makes the zone unwritable (`writable: false`, `unwritable_reason`)
rather than being silently dropped. Decoding and then encoding the scrubbed
fixture gives byte-identical JSON.

**Validation and envelope.** The checks:
- 1 to `max_periods_per_day` periods per day;
- starts on a 15-minute grid, strictly increasing;
- names of 1 to `max_period_name_length` printable ASCII characters;
- whole °F;
- `cool - heat >= setpoint_delta`;
- heat and cool inside `limits`.

`limits` is the device range from the zone's `thermostat` feature
intersected with the envelope. Every period of the submitted week is checked.
The default cool range is `72-85` (an orchestrator choice) so that it covers
the owner's current Away setpoint of 85.

**Results.** `apply_schedule` and `revert_schedule` return one of:
- `applied`;
- `unchanged` (target equals live, so no POST);
- `conflict` (live differs from `base_version`, so no POST);
- `rejected` (validation failed);
- `refused` (one of: kill switch, zone not writable, write cap, read cap,
  offline or stale data, guard latched, not signed in, a 302, or a snapshot that couldn't be written);
- `failed` (Trane said no, a read before the write failed, or HTTP 4xx/5xx on the write);
- `unknown` (timeout or connection error after the write POST may have
  arrived, or a read-back that doesn't match or can't be read).

`preview_schedule` returns `ready`, `unchanged`, `conflict`, `rejected` or
`refused`, and never POSTs to `set_active_schedule`.

**Limits.**
- Writes: 6 POSTs to `set_active_schedule` in any rolling 24 h, counted from
  the audit file, so the count survives a restart. A `sending` line is fsynced
  before each POST, so a crash mid-write still counts. Reverts are not
  counted.
- Reads: 30 schedule reads per rolling hour, in memory.
- One cloud job at a time, through the lock.

**Revert.** It takes `zone` and an optional `snapshot_id` (the latest by
default). The snapshot holds the pre-image and the version the write was
meant to produce. A revert is allowed only when the live version equals that
version; otherwise the result is `conflict`. It skips the envelope and the
write cap, because the pre-image was the owner's own state. It still honours
the kill switch, the write list and the offline check. A revert snapshots the
live state too, so it can be reverted.

**Notices.** After every apply or revert that sent a POST, `notify.py` posts
plain text to `TRANE_NTFY_URL`: zone, tool, reason, result, snapshot id and
the diff. A failed notice is logged and changes nothing else.

**Transport and auth.** The SDK's
`MCPServer.streamable_http_app(json_response=True, stateless_http=True,
transport_security=TransportSecuritySettings(allowed_hosts=…))` serves the
app on `0.0.0.0:8787`. A small ASGI middleware compares
`Authorization: Bearer` with `hmac.compare_digest` and answers 401 before the
SDK sees the request. `TRANE_MCP_ALLOWED_HOSTS` lists the `host:port` values
agents use; the SDK answers 421 to any other Host.

uvicorn's `capture_signals` is overridden to do nothing, so the handlers
`__main__.py` installs stay in charge. On cancellation, the server task is
asked to exit and awaited for at most 5 s.

## Risks / Trade-offs

- **The API is unofficial:**
  - writes of *changed* schedules, failure shapes and hold behaviour are
    untested;
  - the owner's live-test script (`scripts/live_schedule_check.py`) covers
    them before more zones are enabled;
  - mitigations: Basement-only rollout, read-back, `unknown` instead of
    retry.
- **The bearer token is write authority** and crosses the LAN in clear
  text. Mitigations: LAN-only publication, the envelope, the write cap, ntfy
  notices and the kill switch.
- **A confused agent** can make the house uncomfortable within the envelope.
  The tool descriptions require the owner's instruction and a shown diff.
- **ntfy.sh sees the diffs.** These are setpoints and times, no secrets.
- **About 25 new packages.** They are pinned with hashes, and the image build
  checks for musllinux wheels.
