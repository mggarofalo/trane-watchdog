## Context

The owner ran `scripts/live_schedule_check.py` in `mcp` mode against the
running watchdog v0.2.0, on zone Basement, from 2026-12-14 20:44 UTC to
2026-12-15 00:48 UTC. Each step's write was reverted before the next. The
results file stays with the owner; it is not committed because it is a record
of the owner's house.

| Step | What was checked | Result |
|---|---|---|
| 1 | +1 °F on a future period (MON Evening heat) | `applied` in 9.6 s. On the thermostat after about 344 s. The iOS app kept showing the old schedule |
| 2 | +1 °F on the current period (MON Away heat) | `applied` in 6.5 s. The poller saw the zone's active heat setpoint move about 40 s after the apply (20:52:20 apply, 20:53:00 change) |
| 3 | A Saturday-only change | The other six days unchanged |
| 4 | A write while the zone held a temperature | `get_schedule` showed `hold`; the preview warned "Basement is holding a temperature; the schedule takes effect when the hold ends"; `applied`. The owner confirmed the hold was kept and the schedule saved |
| 5 | A 2 °F gap in `raw` mode | Not run |
| 6 | A 3-period day | `applied`; read back with 3 periods. The 07:10 start in `raw` mode was not run |
| 7 | An edit in the phone app between read and apply | `conflict`, no POST |
| 8 | Revert, then the kill switch file | Revert `applied`; then `refused` with no restart |
| 9 | Notices and sign-ins | 12 ntfy notices for 12 POSTs (6 applies, 6 reverts); `conflict` and `refused` sent none. 3 sign-ins in the ledger, all from container starts (one on 2026-12-12, two restarts during the run); the checks caused none |
| 10 | Thermostat offline | Not tested. The owner answered the prompt with the thermostat online, so the write landed (MON Sleep heat 62 to 63) and was reverted by hand. PR #4 makes step 10 revert its own write if it lands |

Also seen during the run:

- The first `get_schedule` after the deploy timed out at 45 s; the retry
  answered in 3.2 s. The poller's reads also time out a couple of times a day
  and recover on the next poll.
- The script's old hold wait spent the 30-reads-an-hour cap. PR #4 fixed the
  script; the cap was not changed.

## Goals / Non-Goals

**Goals:**
- Record in the spec the behaviour the run proved and the watchdog relies on.
- Record what the run did not prove, so nobody reads it as verified.

**Non-Goals:**
- Code changes. Every new scenario is behaviour the code already has.
- Running the untested steps.

## Decisions

**Only behaviour that constrains the watchdog becomes a scenario.** The
scenarios added to `schedule-editing` are the ones the code must keep true: a
write reaches the device and the poller sees it with no restart; one day's
change leaves the others alone; 3 periods round-trip; a write during a hold is
saved without touching the hold; no notice without a POST. Trane-side timing
(9.6 s to apply, about 344 s to reach the thermostat) is recorded here, not in
the spec, because the watchdog doesn't control it.

**The phone app is not the check.** In step 1 the thermostat showed the new
schedule while the iOS app still showed the old one. The docs tell the owner
to check the thermostat, or `get_schedule`, after a write.

**The write list grows.** The checks the docs asked for before any zone
besides the Basement became writable have run, and the owner's deployment
writes `Basement,Living Room,Bedroom` since 2026-12-15. The default stays
empty.

## Open Questions

- **Offline writes (step 10).** The watchdog refuses a write when the latest
  snapshot is `offline` or stale, but what Trane does with a write to an
  offline thermostat is untested.
- **Trane's own rules (step 5, 07:10 start).** The 15-minute grid and the
  3 °F gap stay watchdog-side rules. Trane's answer to a 2 °F gap or a 07:10
  start is unknown, since the watchdog never sends either.
- **The active setpoint before the first write.** Before step 1 the
  Basement's active heat setpoint was 67 while its schedule said 62 and
  `get_schedule` reported `hold` = `schedule`. After the step-2 write and
  revert it followed the schedule (62). Unexplained; recorded as an
  observation, not a rule.
- **First read after a deploy.** One timeout at 45 s, then 3.2 s. Too few
  cases to change the 45 s limit.
