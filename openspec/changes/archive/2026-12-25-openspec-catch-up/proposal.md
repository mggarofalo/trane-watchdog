## Why

The specs on `main` were audited against the code after PRs #2 to #8. They match it closely, but four things the code does and the tests check are not written down, and one test still claims to cover a cap that #6 removed:

- A busy port 8787 turns agent access off and polling goes on (`mcp_server.serve`, `test_busy_port_disables_agent_access_but_keeps_polling`). The agent-access spec says only when the server listens.
- A write's read-back is never refused by the 30-reads-an-hour limit (`ScheduleService._read(..., counted=False)`), though it counts toward the window. The schedule-editing spec says "at most 30 schedule reads", which the read-back can exceed.
- `.github/workflows/openspec.yml` (#8) runs the `OpenSpec strict validate` check on every pull request and push to `main`. The image-release spec covers only the `test` job.
- The Grafana dashboard and alert rules may query only contract metrics, with `job="trane-watchdog"` (`tests/test_grafana.py`). #7 changed the dashboard; nothing in the telemetry contract says the Grafana files are held to it.

## What Changes

- `agent-access`, MCP endpoint: a scenario for a busy port.
- `schedule-editing`, Read limit: a read-back counts toward the hour but is never refused.
- `image-release`: a new requirement for the standalone OpenSpec check.
- `telemetry-contract`: a new requirement that the Grafana files query only contract metrics and labels.
- Tests: one for a read-back at the read limit; `test_revert_skips_the_write_cap_and_envelope` is renamed, and now checks the envelope skip it never exercised.

Out of scope: any change to runtime code, metrics, the Grafana files or `scripts/live_schedule_check.py` (owner tooling, not specified). The live check's resume (#4) and the dashboard's panel list (#7) are not specified, and this change doesn't start specifying them.

## Impact

- Sign-ins: none added, none moved. No runtime code changes.
- Thermostat setters: none called.
- Metric names, labels and label values: unchanged.
- Environment variables: none added, renamed or given a new default.
- Code: `tests/test_schedule_service.py` only.
