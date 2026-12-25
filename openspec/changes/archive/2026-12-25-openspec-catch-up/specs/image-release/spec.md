## ADDED Requirements

### Requirement: OpenSpec check on every pull request
The `OpenSpec` workflow SHALL run a job named `OpenSpec strict validate` on every pull request and every push to `main`, with no path filter, that runs `openspec validate --all --strict --no-interactive` with the CLI pinned to one version and its telemetry turned off (`OPENSPEC_TELEMETRY=0`, `DO_NOT_TRACK=1`). A strict-mode error or warning in any spec or change SHALL fail it.

#### Scenario: Pull request that changes no spec
- **WHEN** a pull request to `main` changes only `trane_watchdog/poller.py`
- **THEN** `OpenSpec strict validate` still runs and reports a result

#### Scenario: Invalid delta
- **WHEN** a pull request adds a change whose delta spec has a requirement with no scenario
- **THEN** `OpenSpec strict validate` fails
