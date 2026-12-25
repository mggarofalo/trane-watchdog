## MODIFIED Requirements

### Requirement: Audit and notices
Every `apply_schedule` and `revert_schedule` that reaches a decision SHALL append one audit result line and log one `schedule_write` line. The result line SHALL hold `t`, `phase`, `tool`, `zone`, `reason`, `result`, `detail`, `posted`, `snapshot_id`, `diff` and `version` (the version last read during the call, or `null`); the before and target versions SHALL be only in the snapshot. The log line SHALL hold `tool`, `zone`, `result`, `posted`, `snapshot_id` and `detail`.

#### Scenario: Applied write
- **WHEN** an apply returns `applied`
- **THEN** the audit file gains one line with `phase` `result`, `result` `applied`, `posted` true, the snapshot id and the read-back `version`, and one notice is posted to `TRANE_NTFY_URL`

#### Scenario: No POST, no notice
- **WHEN** an apply returns `conflict`, or returns `refused` because `writes-disabled` exists
- **THEN** no POST is sent and no notice is posted to `TRANE_NTFY_URL`

## ADDED Requirements

### Requirement: Notice contents
After every `apply_schedule` or `revert_schedule` that sent a POST, the watchdog SHALL post one plain-text notice to `TRANE_NTFY_URL`. Its title SHALL name the zone, tool and result. Its body SHALL hold the tool, zone, result, detail, reason, snapshot id and diff, and no time or version. A failed notice SHALL be logged and SHALL NOT change the result.

#### Scenario: Applied write's notice
- **WHEN** an apply to the Basement with reason `owner asked` returns `applied`
- **THEN** the notice's title is `Basement schedule apply: applied`, and its body names the reason, the snapshot id and each changed day group, and holds no version

#### Scenario: Notice fails
- **WHEN** posting the notice raises a connection error
- **THEN** `notice_failed` is logged and the result is still `applied`
