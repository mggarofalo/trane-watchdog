## 1. Refactoring (behaviour unchanged)

- [x] 1.1 Put one `asyncio.Lock` in `TraneClient` around `read()`, with a test that concurrent reads never overlap (PR #2, `refactor/serialize-cloud-access`)

## 2. Domain and cloud access

- [x] 2.1 `schedule.py`: the agent shape, codec, canonical version, validation with every error listed, envelope intersection, diff. Tests on the scrubbed Basement fixture `tests/fixtures/schedule.json`: byte-identical round trip, the uniform week merged into one group, an unknown wire key makes the zone unwritable, two errors listed together, and the Basement schedule passes the default envelope
- [x] 2.2 `trane_client.py`: `TraneClient.cloud()` holds the lock and yields `CloudRequests`, which provides each zone's schedule endpoints and device limits plus `post_json`/`get_json`. These requests use HTTPS only, go to `www.tranehome.com` or `www.mynexia.com` only, follow no redirects, and never sign in. A 302 raises `SessionExpired`. Add the `schedule` feature to the zones in `tests/fixtures/house.json`. Tests: a foreign host is never requested, a 302 adds no ledger entry and sends no sign-in, a latched guard raises before any request, and a poll waits while a schedule job holds the lock
- [x] 2.3 `schedule_client.py`: POST-and-poll (every 3 s, at most 45 s, `null` means not yet) to read and write a zone schedule, tested against a fake `CloudRequests` with a fake clock

## 3. Policy, storage and notices

- [x] 3.1 `schedule_store.py`: snapshots fsynced under `schedules/<zone-slug>/`, 20 kept per zone; the append-only `schedule-audit.jsonl`; writes counted in the last 24 h. Tests for durability order, pruning, and the count surviving a restart
- [x] 3.2 `notify.py`: one ntfy POST on its own session, with failures logged; tested with a fake session
- [x] 3.3 `schedule_service.py`: get, preview, apply, revert and their results. Tests for each scenario in `schedule-editing`:
  - a stale `base_version` gives `conflict` with no POST
  - an out-of-envelope setpoint gives `rejected`
  - a zone outside the write list gives `refused`
  - the kill switch works without a restart
  - the snapshot exists before the POST
  - a read-back mismatch gives `unknown` with no retry
  - offline and stale give `refused`
  - the 7th write in 24 h gives `refused`
  - a revert after an outside edit gives `conflict`
  - a revert of the latest write gives `applied`
  - the read cap
  - a hold warning
  - audit and notice

## 4. Agent access and wiring

- [x] 4.1 `config.py`: `TRANE_MCP_TOKEN`, `TRANE_MCP_ALLOWED_HOSTS`, `TRANE_SCHEDULE_WRITE_ZONES`, `TRANE_SCHEDULE_HEAT_RANGE`, `TRANE_SCHEDULE_COOL_RANGE` and `TRANE_NTFY_URL`, validated fail-fast, with tests for each message and that the token is never in a message
- [x] 4.2 `mcp_server.py`: four tools with the "apply only on the user's instruction" descriptions, bearer middleware, Host check, and uvicorn without signal capture. Tests: a wrong token gets 401, a foreign Host gets 421, exactly four tools are listed, the descriptions are checked, and a tool call goes end to end on fixtures
- [x] 4.3 `telemetry.py`: `trane_schedule_writes_total{result}`; `logs.py`: hold `mcp` and `uvicorn` at WARNING. Tests for both
- [x] 4.4 `__main__.py`: start the MCP server only with a token, and keep SIGTERM stopping the process within Docker's grace period. Tests: SIGTERM stops a configured process within 10 s, and with no token nothing listens
- [x] 4.5 Extend `tests/test_read_only.py`: `post_url`, `_get_url`, `_api_key_headers` and `nexia` are referenced only in `trane_client.py`

## 5. Packaging and docs

- [x] 5.1 Add `mcp==2.3.0` and `uvicorn==0.56.0` to `pyproject.toml` and regenerate both lock files
- [x] 5.2 `Dockerfile` `EXPOSE 8787`; `compose.yaml` with image `0.2`, and commented agent-access settings and `ports`; `VERSION` 0.2.0
- [x] 5.3 Docs: a new `docs/agent-access.md` (setup, Claude Code `.mcp.json`, tools, envelope, kill switch, revert); update `docs/configuration.md`, `docs/metrics.md`, `docs/operations.md`, `docs/development.md` and `README.md`

## 6. Owner's manual check (not run by agents)

- [x] 6.1 Write `scripts/live_schedule_check.py` and its runbook in `docs/agent-access.md`, covering build spec section 8 (`WRITE_ZONES=Basement`):
  - +1 °F on a future period
  - an edit of the current period
  - SAT only
  - a write during a hold
  - a 2 °F gap sent raw
  - a 3-period day and a 07:10 start
  - an iOS edit between preview and apply
  - revert and the kill switch
  - the ntfy notice, with the sign-in ledger unchanged
  - optional: thermostat offline

  The owner runs it with the orchestrator after merge. Agents never run it. A follow-up change folds the results into the specs before more zones are enabled
