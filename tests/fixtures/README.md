# Test fixtures

`house.json` is a Trane Home "house" document in the shape `nexia` 2.13.0
reads with `NexiaHome.update_from_json()`. It was derived by hand from the
library's own test fixture `tests/fixtures/ux360_zoned.json` (bdraco/nexia,
tag `2.13.0`, Apache License 2.0), not from the owner's account:

- trimmed to the fields the library reads for the values this service maps;
- every URL moved to `example.invalid`, action links, serial numbers and
  location fields removed;
- three zones (Living Room, Bedroom, Basement), unit F, and the values of the
  owner's system as first read on 2026-12-12: status `System Idle`, fan `Auto`,
  outdoor 45, humidity 40 %, compressor 0, modes `AUTO`/`HEAT`/`AUTO`,
  zone status `idle`, run mode `schedule` ("Run Schedule"). The temperatures
  and setpoints are made up.

Tests that need other states (offline, holds, unknown strings, Celsius) copy
this document and change the copy.
