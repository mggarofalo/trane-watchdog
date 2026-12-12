## MODIFIED Requirements

### Requirement: Data directory
`TRANE_DATA_DIR` SHALL default to `/data`. The sign-in ledger SHALL be `logins.json`, the credential fingerprint salt `login.salt` and the library's device state `nexia.conf` in that directory, and the watchdog SHALL sign in with brand `trane` and device name `trane-watchdog`.

#### Scenario: Default paths
- **WHEN** `TRANE_DATA_DIR` is unset
- **THEN** the ledger is `/data/logins.json`, the salt is `/data/login.salt` and the device state is `/data/nexia.conf`
