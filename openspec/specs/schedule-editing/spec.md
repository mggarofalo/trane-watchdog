# schedule-editing Specification

## Purpose

Defines how zone schedules are read and changed for agents: the schedule
shape and wire codec, validation and the owner's envelope, the apply
lifecycle (conflict, snapshot, write, read-back), revert, limits, the kill
switch, trusted hosts, the audit trail and the owner's notices.

## Requirements

### Requirement: Schedule shape
A zone's schedule SHALL be presented to agents as `zone`, `version`, `hold` (`schedule`, `hold` or `other`), `writable`, `limits` (`heat` and `cool` ranges, `min_gap`, `max_periods`, `name_len`) and `groups`. Each group SHALL hold `days` (from `SUN`..`SAT`) and `periods`, each period holding `name`, `start` as `HH:MM`, and whole-degree `heat` and `cool`. Days with identical periods SHALL be merged into one group; every day SHALL appear exactly once.

#### Scenario: Owner's uniform week
- **WHEN** every day of the Basement's wire schedule is Home 360 70/78, Away 480 62/85, Evening 1080 70/78 and Sleep 1320 62/82
- **THEN** `get_schedule` returns one group with all seven days and periods Home `06:00`, Away `08:00`, Evening `18:00` and Sleep `22:00`

### Requirement: Wire codec and version
Wire minutes, `value.heat`/`value.cool` and day order SHALL be handled only by the codec in `schedule.py`. `version` SHALL be `sha256:` followed by the hex SHA-256 of the canonical JSON (sorted keys, compact separators) of the wire `{temperature_scale, days}`.

#### Scenario: Codec round trip
- **WHEN** the scrubbed fixture `tests/fixtures/schedule.json` is decoded and encoded again
- **THEN** the encoded JSON is byte-identical to the fixture's wire options

#### Scenario: Unknown wire key
- **WHEN** a period in the wire schedule carries a key other than `name`, `time` and `value`
- **THEN** the zone is reported with `writable: false` and an `unwritable_reason`, and `apply_schedule` on it returns `refused`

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

### Requirement: Envelope
A write SHALL be allowed only for a zone named in `TRANE_SCHEDULE_WRITE_ZONES`, and only with every heat setpoint inside `TRANE_SCHEDULE_HEAT_RANGE` (default `60-74`) and every cool setpoint inside `TRANE_SCHEDULE_COOL_RANGE` (default `72-85`), each intersected with the device limits. A zone outside the write list SHALL give `refused`. A setpoint outside the ranges SHALL give `rejected`. Neither SHALL be escalated or posted.

#### Scenario: Out-of-envelope setpoint
- **WHEN** an agent applies a Basement week with a heat setpoint of 76 and the default ranges
- **THEN** the result is `rejected` and no POST is sent

#### Scenario: Zone outside the write list
- **WHEN** `TRANE_SCHEDULE_WRITE_ZONES` is `Basement` and an agent applies a schedule to `Bedroom`
- **THEN** the result is `refused` and no POST is sent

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

### Requirement: No retries
A write SHALL never be retried. Each `polling_path` SHALL be polled every 3 seconds for at most 45 seconds, a `null` body meaning "not ready yet". A timeout, connection error, HTTP 5xx or unreadable reply once the write POST may have been sent SHALL give `unknown`. A write SHALL run to its end even if the agent's request is cancelled.

#### Scenario: Polling times out
- **WHEN** the write's `polling_path` returns `null` for 45 seconds
- **THEN** the result is `unknown` and the write is not sent again

### Requirement: Snapshots
Before posting a write, the watchdog SHALL write a snapshot to `$TRANE_DATA_DIR/schedules/<zone-slug>/<snapshot_id>.json` and fsync it. The snapshot SHALL hold the pre-write wire schedule, its version and the version the write is meant to produce. If the snapshot can't be written, nothing SHALL be posted. The watchdog SHALL keep the newest 20 snapshots per zone.

#### Scenario: Snapshot durable before the POST
- **WHEN** an apply reaches the write step
- **THEN** the snapshot file exists before the POST to `set_active_schedule` is sent

#### Scenario: Data directory not writable
- **WHEN** the snapshot can't be written
- **THEN** the result is `refused` and no POST is sent

### Requirement: Revert
`revert_schedule` SHALL write a snapshot's pre-write schedule back through the same apply path. It defaults to the zone's newest snapshot. It SHALL be allowed only when the live version equals the version that snapshot's write was meant to produce; otherwise the result is `conflict`. A revert SHALL skip the envelope ranges. It SHALL still honour the kill switch, the write list and the offline check.

#### Scenario: Revert after an outside edit
- **WHEN** the owner changed the Basement schedule in the phone app after an agent's write, and an agent then reverts that write
- **THEN** the result is `conflict` and no POST is sent

#### Scenario: Revert of the latest write
- **WHEN** an agent reverts the latest Basement write and nothing has changed since
- **THEN** the pre-write schedule is posted, and the result is `applied` once the read-back matches

### Requirement: Kill switch
While the file `$TRANE_DATA_DIR/writes-disabled` exists, every `apply_schedule` and `revert_schedule` SHALL return `refused` and post nothing. The file SHALL be checked when the call starts and again just before the POST, so no restart is needed.

#### Scenario: Kill switch touched
- **WHEN** the owner creates `writes-disabled` in the data directory while the watchdog runs
- **THEN** the next `apply_schedule` returns `refused` and no POST is sent

### Requirement: Writes need a fresh, online house and a session
`apply_schedule` and `revert_schedule` SHALL return `refused` without contacting Trane in these cases:
- the poller has no fresh snapshot, or its system state is `offline`;
- the sign-in guard is latched;
- the session isn't signed in.

No schedule request SHALL sign in. A schedule request answered with HTTP 302 SHALL end as `refused`, and the poller's next read SHALL sign in through the guard.

#### Scenario: Thermostat offline
- **WHEN** the latest snapshot's system state is `offline`
- **THEN** `apply_schedule` returns `refused` and no request is sent to Trane

#### Scenario: Session expired
- **WHEN** a schedule read is answered with HTTP 302
- **THEN** the result is `refused`, and no sign-in request is sent and no ledger entry is added

### Requirement: Trusted hosts only
Every schedule request, including each `polling_path` GET, SHALL go only to `https://www.tranehome.com` or `https://www.mynexia.com`, and its final response URL SHALL be on one of them. A `polling_path` on another host SHALL NOT be fetched. Redirects SHALL NOT be followed. `polling_path` values SHALL NOT be logged.

#### Scenario: Foreign polling host
- **WHEN** `get_active_schedule` returns a `polling_path` on `https://evil.example.invalid`
- **THEN** that URL is never requested, `get_schedule` reports an error, and `apply_schedule` returns `failed` without posting

### Requirement: Audit and notices
Every `apply_schedule` and `revert_schedule` that reaches a decision SHALL append one audit result line and log one `schedule_write` line. The result line SHALL hold `t`, `phase`, `tool`, `zone`, `reason`, `result`, `detail`, `posted`, `snapshot_id`, `diff` and `version` (the version last read during the call, or `null`); the before and target versions SHALL be only in the snapshot. The log line SHALL hold `tool`, `zone`, `result`, `posted`, `snapshot_id` and `detail`.

#### Scenario: Applied write
- **WHEN** an apply returns `applied`
- **THEN** the audit file gains one line with `phase` `result`, `result` `applied`, `posted` true, the snapshot id and the read-back `version`, and one notice is posted to `TRANE_NTFY_URL`

#### Scenario: No POST, no notice
- **WHEN** an apply returns `conflict`, or returns `refused` because `writes-disabled` exists
- **THEN** no POST is sent and no notice is posted to `TRANE_NTFY_URL`

### Requirement: Intent recorded before each write
Before each write POST, the watchdog SHALL append and fsync a `sending` line to `$TRANE_DATA_DIR/schedule-audit.jsonl`, and SHALL post nothing if it can't.

#### Scenario: Audit not writable
- **WHEN** the `sending` line can't be written
- **THEN** the result is `refused` and no POST is sent

### Requirement: Schedule only
The schedule tools SHALL change only the zone's weekly schedule. They SHALL NOT change holds, resume the schedule, or change mode or fan. When the zone's hold is `hold`, `preview_schedule` and `apply_schedule` SHALL add a warning that the zone holds a temperature and the schedule takes effect only after the hold ends.

#### Scenario: Zone in hold
- **WHEN** the Basement's hold is `hold` and an agent previews a change
- **THEN** `warnings` says the zone is in a hold

#### Scenario: Write during a hold
- **WHEN** the Basement's hold is `hold` and an agent applies a change to its schedule
- **THEN** the result is `applied`, `warnings` says the schedule takes effect when the hold ends, and the zone's hold is still `hold` afterwards

### Requirement: Read limit
The watchdog SHALL make at most 30 schedule reads (`get_active_schedule` jobs) for `get_schedule`, `preview_schedule` and the re-read that starts an apply or revert in any rolling hour; over that, the call SHALL return `refused` without contacting Trane. A write's read-back SHALL count toward the hour but SHALL never be refused, so a write that was posted is always read back. There SHALL be no limit on the number of writes: every write is one the owner asked for.

#### Scenario: Thirty-first read in an hour
- **WHEN** 30 schedule reads have been made in the last hour and an agent calls `get_schedule`
- **THEN** the call is refused and Trane is not contacted

#### Scenario: Read-back at the limit
- **WHEN** 29 schedule reads have been made in the last hour and an agent applies a change to the Basement
- **THEN** the apply's re-read is the 30th read, the write is posted and read back, the result is `applied`, and the next `get_schedule` is refused

#### Scenario: Many writes in a day
- **WHEN** an agent applies eight changes to the Basement in a row, each against the latest version
- **THEN** every one is posted and returns `applied`

#### Scenario: Process killed mid-write
- **WHEN** the process dies after an apply's POST and before its result line
- **THEN** the audit file still holds that write's `sending` line

### Requirement: Notice contents
After every `apply_schedule` or `revert_schedule` that sent a POST, the watchdog SHALL post one plain-text notice to `TRANE_NTFY_URL`. Its title SHALL name the zone, tool and result. Its body SHALL hold the tool, zone, result, detail, reason, snapshot id and diff, and no time or version. A failed notice SHALL be logged and SHALL NOT change the result.

#### Scenario: Applied write's notice
- **WHEN** an apply to the Basement with reason `owner asked` returns `applied`
- **THEN** the notice's title is `Basement schedule apply: applied`, and its body names the reason, the snapshot id and each changed day group, and holds no version

#### Scenario: Notice fails
- **WHEN** posting the notice raises a connection error
- **THEN** `notice_failed` is logged and the result is still `applied`
