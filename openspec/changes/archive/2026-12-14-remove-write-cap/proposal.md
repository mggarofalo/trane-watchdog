## Why

The owner said: "remove the limit. nonsense." and "I don't have agents autonomously changing my schedules". The cap of 6 applies per rolling 24 hours was added in design to limit a runaway agent, but every change is one the owner asked for and approved after a preview. On 2026-12-15 the cap, already spent by the live checks, refused a normal three-zone change.

## What Changes

- Remove the daily write cap: `apply_schedule` no longer counts posted applies in the audit file or refuses a seventh write.
- Revert no longer mentions skipping the cap.
- The 30-reads-an-hour limit stays.
- The audit file's `sending` line stays, so the audit still shows a write whose process died before its result line.

## Impact

- `trane_watchdog/schedule_service.py`, `trane_watchdog/schedule_store.py`, their tests.
- `docs/agent-access.md`, `docs/configuration.md`, `docs/operations.md`.
- Spec `schedule-editing`: Revert, Rate limits.
