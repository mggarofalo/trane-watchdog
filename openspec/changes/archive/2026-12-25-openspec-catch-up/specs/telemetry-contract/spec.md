## ADDED Requirements

### Requirement: Grafana files use the contract
Every query in `grafana/trane.json` (the dashboard) and `grafana/trane.yaml` (the alert rules) SHALL name only metrics listed in this spec, SHALL select `job="trane-watchdog"`, and SHALL filter only on `job` and the labels listed in this spec. The test suite SHALL fail otherwise.

#### Scenario: Panel queries a metric the watchdog doesn't export
- **WHEN** a dashboard panel queries `trane_zone_humidity_ratio`
- **THEN** the Grafana test fails and names the metric

#### Scenario: Query without the job
- **WHEN** an alert rule queries `trane_login_blocked` without `job="trane-watchdog"`
- **THEN** the Grafana test fails
