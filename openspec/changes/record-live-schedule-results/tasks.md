## 1. Record the live results

- [x] 1.1 Add the scenarios the live run proved to the `schedule-editing` delta spec (three-period day, one day changed, current period edited, no POST no notice, write during a hold), and record the untested steps and the unexplained setpoint as open questions in `design.md`
- [x] 1.2 Rewrite "Live checks before widening the write list" in `docs/agent-access.md` as a record of what was verified and what wasn't; say the phone app caches schedules, so check the thermostat; say the owner's write list covers `Basement,Living Room,Bedroom` since 2026-12-15

## 2. Manual checks for the owner (not blocking)

- [x] 2.1 Record that step 5 and the 07:10 start (`raw` mode) and step 10 (thermostat offline) were not run, in `design.md` and `docs/agent-access.md`, so a later run can pick them up; the script's docstring already describes them
