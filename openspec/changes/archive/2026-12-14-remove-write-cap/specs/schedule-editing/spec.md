## MODIFIED Requirements

### Requirement: Revert
`revert_schedule` SHALL write a snapshot's pre-write schedule back through the same apply path. It defaults to the zone's newest snapshot. It SHALL be allowed only when the live version equals the version that snapshot's write was meant to produce; otherwise the result is `conflict`. A revert SHALL skip the envelope ranges. It SHALL still honour the kill switch, the write list and the offline check.

#### Scenario: Revert after an outside edit
- **WHEN** the owner changed the Basement schedule in the phone app after an agent's write, and an agent then reverts that write
- **THEN** the result is `conflict` and no POST is sent

#### Scenario: Revert of the latest write
- **WHEN** an agent reverts the latest Basement write and nothing has changed since
- **THEN** the pre-write schedule is posted, and the result is `applied` once the read-back matches

## REMOVED Requirements

### Requirement: Rate limits
**Reason**: The owner said "remove the limit. nonsense." Agents change schedules only on the owner's instruction, so a daily write cap only blocked the owner. The read limit moves to its own requirement.
**Migration**: None. Writes are no longer counted; the audit file is unchanged.

## ADDED Requirements

### Requirement: Read limit
The watchdog SHALL make at most 30 schedule reads (`get_active_schedule` jobs) in any rolling hour; over that, the call SHALL return `refused` without contacting Trane. There SHALL be no limit on the number of writes: every write is one the owner asked for.

#### Scenario: Thirty-first read in an hour
- **WHEN** 30 schedule reads have been made in the last hour and an agent calls `get_schedule`
- **THEN** the call is refused and Trane is not contacted

#### Scenario: Many writes in a day
- **WHEN** an agent applies eight changes to the Basement in a row, each against the latest version
- **THEN** every one is posted and returns `applied`

#### Scenario: Process killed mid-write
- **WHEN** the process dies after an apply's POST and before its result line
- **THEN** the audit file still holds that write's `sending` line
