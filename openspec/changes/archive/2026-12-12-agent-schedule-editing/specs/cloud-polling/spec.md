## MODIFIED Requirements

### Requirement: Read-only access
The watchdog SHALL NOT call any `nexia` method that changes the thermostat, a zone or an automation (`set_*`, `call_*`, `select_*`, `activate`), and the test suite SHALL fail if the watchdog's code references one. The only write to Trane Home SHALL be a POST of a zone's weekly schedule to that zone's `set_active_schedule` action, made by schedule editing. `nexia`'s request helpers and session SHALL be used only in `trane_client.py`.

#### Scenario: A setter appears in the code
- **WHEN** a module in the watchdog package calls `zone.set_heat_cool_temp(...)`
- **THEN** the read-only test fails and names the method

#### Scenario: Request helper outside the Trane client
- **WHEN** a module other than `trane_client.py` references `post_url` or `_get_url`
- **THEN** the read-only test fails and names the module

## ADDED Requirements

### Requirement: One cloud conversation at a time
Every read of the house and every schedule job SHALL hold the same lock for its whole duration. A schedule job is a schedule read, or an apply or revert from its re-read through its read-back. Two requests to Trane Home SHALL never be in flight at once.

#### Scenario: Poll during an apply
- **WHEN** the poll timer fires while an apply is waiting for its `polling_path`
- **THEN** the poll's read starts only after the apply has finished
