## MODIFIED Requirements

### Requirement: Validation
`preview_schedule` and `apply_schedule` SHALL list every validation error, give `rejected`, and post nothing when: a day is missing, repeated or unknown; a day has 0 or more than `max_periods_per_day` periods; a start is off the 15-minute grid or starts don't strictly increase; a name isn't 1 to `max_period_name_length` printable ASCII characters; a setpoint isn't whole; `cool - heat` < `setpoint_delta`; or a setpoint is outside `limits`. Device limits SHALL come from the zone's JSON.

#### Scenario: Two errors
- **WHEN** a submitted Monday has a period starting `07:10` and another with heat 72 and cool 74
- **THEN** the result is `rejected`, `errors` names both problems, and no POST is sent

#### Scenario: Basement schedule passes the default envelope
- **WHEN** the Basement's schedule as read live on 2026-12-12 (heat 62 and 70, cool 78, 82 and 85) is previewed with `TRANE_SCHEDULE_HEAT_RANGE` and `TRANE_SCHEDULE_COOL_RANGE` unset
- **THEN** `errors` is empty

#### Scenario: Three-period day
- **WHEN** an agent applies a Basement week in which one day has 3 periods and every other day keeps its 4
- **THEN** `errors` is empty, the result is `applied`, and `get_schedule` reads that day back with 3 periods

### Requirement: Apply lifecycle
Under one hold of the cloud lock, `apply_schedule` SHALL re-read the live schedule; return `conflict` if its version differs from `base_version`, or `unchanged` if it equals the target, posting nothing; otherwise snapshot, POST to `set_active_schedule`, and after `Schedule saved successfully.` read back. The result SHALL be `applied` when the read-back matches, `unknown` when it doesn't or can't be read, and `failed` when Trane answers anything but success.

#### Scenario: Unchanged target
- **WHEN** the submitted week equals the live schedule
- **THEN** the result is `unchanged` and no POST is sent

#### Scenario: Stale base version
- **WHEN** the owner edited the Basement schedule in the phone app after the agent's `get_schedule`
- **THEN** `apply_schedule` with the old `base_version` returns `conflict` and no POST is sent

#### Scenario: Read-back mismatch
- **WHEN** Trane reports `Schedule saved successfully.` but the read-back differs from the target
- **THEN** the result is `unknown` and the write is not sent again

#### Scenario: One day changed
- **WHEN** an agent applies a Basement week that differs from the live one only in `SAT`
- **THEN** the result is `applied`, and the read-back shows `SUN` to `FRI` with the same periods as before the write

#### Scenario: Current period edited
- **WHEN** an agent raises the heat setpoint of the Basement's current period by 1 °F and the result is `applied`
- **THEN** the poller's next reading reports the zone's new active heat setpoint, with no restart of the watchdog and no sign-in

### Requirement: Audit and notices
Every `apply_schedule` and `revert_schedule` that reaches a decision SHALL append one result line and log one `schedule_write` line. Each entry SHALL hold the time, tool, zone, reason, result, versions, snapshot id and diff. After every call that sent a POST, the watchdog SHALL post a plain-text notice with the same facts to `TRANE_NTFY_URL`. A failed notice SHALL be logged and SHALL NOT change the result.

#### Scenario: Applied write
- **WHEN** an apply returns `applied`
- **THEN** the audit file gains one line with `result` `applied`, and one notice is posted to `TRANE_NTFY_URL`

#### Scenario: No POST, no notice
- **WHEN** an apply returns `conflict`, or returns `refused` because `writes-disabled` exists
- **THEN** no POST is sent and no notice is posted to `TRANE_NTFY_URL`

### Requirement: Schedule only
The schedule tools SHALL change only the zone's weekly schedule. They SHALL NOT change holds, resume the schedule, or change mode or fan. When the zone's hold is `hold`, `preview_schedule` and `apply_schedule` SHALL add a warning that the zone holds a temperature and the schedule takes effect only after the hold ends.

#### Scenario: Zone in hold
- **WHEN** the Basement's hold is `hold` and an agent previews a change
- **THEN** `warnings` says the zone is in a hold

#### Scenario: Write during a hold
- **WHEN** the Basement's hold is `hold` and an agent applies a change to its schedule
- **THEN** the result is `applied`, `warnings` says the schedule takes effect when the hold ends, and the zone's hold is still `hold` afterwards
