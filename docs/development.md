# Development and releases

[Home](../README.md) · [Metrics](metrics.md)

## Set up and test

Python 3.12.

```sh
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest -q
openspec validate --all --strict
```

CI runs the same steps in the `test` job. The `OpenSpec strict validate` check
(`.github/workflows/openspec.yml`) also runs the OpenSpec validation on every
pull request. `main` requires `test`, `build and push` and
`OpenSpec strict validate` to pass before a merge.

The tests never reach the network: an autouse fixture in `tests/conftest.py`
makes every socket connection fail. Reads and sign-ins run through the real
`nexia` code against a fake aiohttp session, and the house data comes from the
scrubbed fixtures `tests/fixtures/house.json` and `schedule.json` (their
provenance is in `tests/fixtures/README.md`). Schedule tests run against a
fake Trane; the MCP tests drive the real Starlette app in-process. Never point a test or a dev run at the real Trane
cloud: repeated sign-ins can lock the owner's account.

| File | Responsibility |
|---|---|
| `trane_watchdog/config.py` | Environment variables and fail-fast validation |
| `trane_watchdog/snapshot.py` | Snapshot types, closed enums, change diff |
| `trane_watchdog/trane_client.py` | The only `nexia` importer: guarded sign-in, reads (one at a time, under the cloud lock), mapping to a snapshot, and `CloudRequests` for schedule requests (trusted hosts, no redirects, never a sign-in) |
| `trane_watchdog/schedule.py` | Schedule shape, wire codec, version, validation, diff (pure) |
| `trane_watchdog/schedule_client.py` | Schedule POST-and-poll on `CloudRequests` |
| `trane_watchdog/schedule_store.py` | Snapshots, the audit file, the kill switch |
| `trane_watchdog/schedule_service.py` | Schedule policy: envelope, limits, conflicts, snapshot, read-back, revert, audit, notices |
| `trane_watchdog/notify.py` | ntfy notices on their own HTTP session |
| `trane_watchdog/mcp_server.py` | The MCP tools, bearer auth, Host check, uvicorn without signal capture |
| `trane_watchdog/files.py` | Durable small-file writes |
| `trane_watchdog/login_guard.py` | Sign-in ledger, spacing and the persistent rejection latch |
| `trane_watchdog/poller.py` | Poll loop, backoff, results, latest snapshot |
| `trane_watchdog/telemetry.py` | The only OpenTelemetry importer: every instrument |
| `trane_watchdog/logs.py` | JSON log format, quiet library loggers |
| `trane_watchdog/__main__.py` | Wiring and signal handling |
| `grafana/` | Alert rules and dashboard for the observability stack |
| `.github/image_tags.py` | Release tag validation and `latest`/`stable` promotion |
| `scripts/live_schedule_check.py` | The owner's live checks of schedule editing; never run by tests or agents |

### Updating dependencies

Direct dependencies are pinned in `pyproject.toml`; the lock files pin
everything with hashes. After changing a pin:

```sh
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.lock
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 --generate-hashes -o requirements-dev.lock
```

The image installs prebuilt wheels only, so a new compiled dependency must
publish `musllinux` wheels for x86_64 and aarch64. Bumping `nexia` deserves a
careful read of its changelog: a change to sign-in or redirect handling can
change how often the watchdog signs in.

## Image tags

Registry: `ghcr.io/mggarofalo/trane-watchdog`; platforms: `linux/amd64`,
`linux/arm64`. The policy is the same as wan-watchdog's.

| Tag | Promotion policy |
|---|---|
| `X.Y.Z` | Matching `vX.Y.Z` Git tag |
| `X.Y` | Final releases in that minor line |
| `X` | Final releases in that major line; never for `0.*` |
| `latest` | Every successful push to `main` |
| `stable` | Final `vX.Y.0` releases only |
| `<branch>`, `sha-<commit>` | Every pushed build |

Pull request builds build both architectures and publish nothing. Manual
dispatch moves neither `latest` nor `stable`.

## Cut a release

1. Update `VERSION` in `trane_watchdog/__init__.py` and the docs.
2. Open a PR and wait for CI.
3. Merge, then tag that commit `vX.Y.Z` and push the tag.
4. Wait for the tag build to publish both architectures and pass the smoke test.
5. Update the image tag in the deployed `compose.yaml` if the minor version changed.
