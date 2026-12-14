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

Each zone also carries a `schedule` feature (limits as read live on
2026-12-12: 4 periods a day, names up to 10 characters). Its action links
point at the real endpoint paths on `www.tranehome.com`, with the made-up
device id `0000000001-<zone>`; tests never send them anywhere.

`schedule.json` is the polling reply for the Basement's active schedule as
read live on 2026-12-12: the same four periods every day (Home 06:00 70/78,
Away 08:00 62/85, Evening 18:00 70/78, Sleep 22:00 62/82). It is the only
verified schedule sample; the other zones' schedules differ and are not
modelled.
