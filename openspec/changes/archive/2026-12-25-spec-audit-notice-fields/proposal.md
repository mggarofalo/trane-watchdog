## Why

The schedule-editing spec says each audit and log entry holds "the time, tool, zone, reason, result, versions, snapshot id and diff", and that the ntfy notice carries "the same facts". The code (`ScheduleService._finish` and `_notice`) and `docs/agent-access.md` say otherwise. The audit result line holds one `version`, the schedule's version as last read during the call. The versions before and after the write are kept only in the snapshot. The notice has no time and no version. The owner chose to make the spec describe what the code does.

## What Changes

- schedule-editing, Audit and notices (modified): list the exact fields of the audit result line and the `schedule_write` log line. Say that the before and target versions are only in the snapshot.
- schedule-editing, Notice contents (added): the notice's title and body fields, with no time or version.

Out of scope: any code or docs change. The audit file, the log line and the notice stay as they are.

## Impact

- Sign-ins: none added, none moved.
- Thermostat setters: none called.
- Metric names, labels and label values: unchanged.
- Environment variables: unchanged.
- Code: none.
