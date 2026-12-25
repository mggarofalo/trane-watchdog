## MODIFIED Requirements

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
