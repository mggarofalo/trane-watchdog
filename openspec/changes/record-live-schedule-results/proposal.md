## Why

`docs/agent-access.md` asked for the live schedule checks to be recorded in a
follow-up OpenSpec change before the zone write list grew. The owner ran
`scripts/live_schedule_check.py` against the running watchdog (v0.2.0, zone
Basement) from 2026-12-14 20:44 UTC to 2026-12-15 00:48 UTC, and asked for the
results to be recorded. This change turns what the run proved into scenarios
in the `schedule-editing` spec, and records what it did not prove as open
questions.

## What Changes

- **Spec scenarios for verified behaviour.** The `schedule-editing` spec gains
  scenarios for what the live run proved and the watchdog relies on:
  - an edit of the current period reaches the thermostat without a restart,
    and the poller's next reading shows the new active setpoint;
  - a change to one day leaves the other days untouched;
  - a 3-period day is accepted and reads back with 3 periods;
  - a write during a hold is saved and the hold is kept;
  - a `conflict` or `refused` call posts no notice.
- **Docs.** The "Live checks" section of `docs/agent-access.md` becomes a
  record of what was verified and what wasn't. It notes that the phone app
  caches schedules, so the thermostat is the place to check a write, and that
  the owner's write list covers `Basement,Living Room,Bedroom` since
  2026-12-15.
- **Open questions** (in `design.md`, not requirements): writes while the
  thermostat is offline, what Trane does with a 2 °F gap or an off-grid start,
  and an active setpoint that differed from the schedule before the first
  write.

No code changes. Every new scenario describes behaviour the code already has.

**Sign-in attempts.** None added and none moved. The live run confirmed that
schedule calls caused no sign-ins: the ledger's 3 sign-ins all came from
container starts.

**Thermostat setters.** This change calls none. (The checks it records used
the existing schedule tools, which POST only to `set_active_schedule`.)

**Metric names and labels.** None change.

**Environment variables.** None added, renamed or given a new default. The
owner's deployment now sets `TRANE_SCHEDULE_WRITE_ZONES` to
`Basement,Living Room,Bedroom`; the default stays empty.

### Out of scope

- Running the untested steps: step 5 and the 07:10 start in `raw` mode, and
  step 10 (thermostat offline).
- Changing the read cap (30 an hour), the write cap, the envelope ranges, the
  15-minute grid or the 3 °F gap rule.
- Explaining the active setpoint of 67 seen before the first write.
- Any change to the poller's timeouts.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `schedule-editing`: scenarios for the behaviour proved live; no requirement
  text changes.

## Impact

`openspec/specs/schedule-editing/spec.md` and `docs/agent-access.md`. No code,
configuration defaults, metrics or Grafana files change.
