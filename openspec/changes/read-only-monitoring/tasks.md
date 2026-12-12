## 1. Project and tooling

- [ ] 1.1 Add `pyproject.toml` (ruff and pytest settings, pinned direct dependencies) and the hashed `requirements.lock` and `requirements-dev.lock`; verify `pip install --require-hashes -r requirements-dev.lock` succeeds in a fresh Python 3.12 venv
- [ ] 1.2 Add the `trane_watchdog` package with `VERSION = "0.1.0"`, an autouse test fixture that refuses any socket connection, and the scrubbed three-zone fixture `tests/fixtures/house.json` derived from the `nexia` 2.13.0 test fixture `ux360_zoned.json` (provenance in `tests/fixtures/README.md`); verify the library loads it with `update_from_json` and `pytest` passes

## 2. Configuration

- [ ] 2.1 Implement `config.py` (required settings, `CHANGE_ME` rejection, `TRANE_POLL_INTERVAL` default and minimum, `TRANE_DATA_DIR` paths, messages that never echo secrets) with tests for every scenario in `watchdog-configuration`; document the variables in `docs/configuration.md`

## 3. Snapshot and Trane client

- [ ] 3.1 Implement `snapshot.py` (frozen snapshot types, closed enums, diff of two snapshots) with tests for the diff
- [ ] 3.2 Implement the mapping from a loaded `NexiaHome` to a snapshot in `trane_client.py` (one thermostat, unit `F`, enum mapping with `other` and a once-per-process WARN) with fixture tests for the owner's idle system, `NOT CONNECTED`, an unknown status, a permanent hold, Celsius and two thermostats
- [ ] 3.3 Add the read-only test: introspect `nexia`'s setter methods (`set_*`, `call_*`, `select_*`, `activate`) and fail if any name is referenced in the package; verify by temporarily adding a call and seeing the test fail

## 4. Sign-in guard

- [ ] 4.1 Implement `login_guard.py` (append-and-fsync ledger, 6 per 24 h budget, corrupt-ledger reset, rejection latch, count for the metric) with tests using a fake clock and a temporary directory
- [ ] 4.2 Implement `GuardedNexiaHome.login()` and `TraneClient.poll()` (guard before every sign-in including the 302 path, failure classification, `ok`/`not_modified`/signed-in check) with tests that patch the library's `login`/`update` and never open a socket: 401 latches, 503 doesn't, a 302-driven sign-in is recorded, an unwritable ledger sends nothing

## 5. Poller

- [ ] 5.1 Implement `poller.py` (cadence with jitter, doubling backoff capped at 1800 s, result counts, snapshot and fetch time, change logging, never raising) with tests using a fake client, clock and sleep for every scenario in the cadence, backoff, results and change-logging requirements

## 6. Telemetry and logs

- [ ] 6.1 Implement `logs.py` (JSON lines, library loggers held at WARNING, 200-character exception text, no tracebacks) with tests
- [ ] 6.2 Implement `telemetry.py` (all thirteen instruments as observable callbacks over the poller and guard, staleness rule, resource attributes, OTLP/HTTP exporter at 60 s) with tests through an in-memory reader checking names, empty units, label sets, state-set values and staleness; document the metrics in `docs/metrics.md`
- [ ] 6.3 Wire `__main__.py` (validate config, then logging, telemetry, session and poller; SIGTERM and SIGINT shut down and flush) and verify `python -m trane_watchdog` with no environment prints `TRANE_USERNAME is required` and exits 2

## 7. Image and release

- [ ] 7.1 Add `Dockerfile`, `.dockerignore` and `compose.yaml` per `container-image`; verify `docker buildx build --platform linux/amd64,linux/arm64 .` succeeds and the image exits 2 with `TRANE_USERNAME is required`
- [ ] 7.2 Add `.github/image_tags.py` with its tests, and extend `.github/workflows/publish.yml` with the full `test` job and the `build and push` job (multi-arch, provenance, SBOM, serialised publishing, smoke test); verify `actionlint` passes and CI is green on the pull request
- [ ] 7.3 Update `AGENTS.md` (commands matching CI, architecture), `README.md` and add `docs/development.md` (tests, image tags, cutting a release) and `docs/operations.md` (deploying, the data directory owner, the first-deploy checks)

## 8. Grafana

- [ ] 8.1 Draft `grafana/trane.yaml` (the six alert rules, folder `Trane`, the observability stack's conventions) and `grafana/trane.json` (dashboard in folder `Trane`), querying only names and labels from `telemetry-contract` with `job="trane-watchdog"`; verify the YAML parses, the JSON loads, and every metric they query is one the telemetry tests export

## Workflow follow-up

- Owner, after the first deploy (also listed in `docs/operations.md`): read the series names back from Prometheus and confirm there is no doubled `_total` or unit suffix; watch 48 hours of `trane_logins_last_24h` and the sign-in log for session lifetime; check whether the phone app stays signed in; unplug the thermostat briefly and confirm `trane_system_state{state="offline"}` goes to 1; check whether `not_modified` ever appears.
- Run `openspec archive read-only-monitoring -y` as the last commit on `feat/read-only-monitoring`.
