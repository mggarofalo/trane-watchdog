# image-release Specification

## Purpose

Defines the GitHub Actions checks and the image publishing policy: which
checks gate a build, how release tags are validated against the application
version, which registry tags each build gets, and the smoke test of the
published image.

## Requirements

### Requirement: Checks gate every image build
On every push to any branch, every `v*` tag push, every pull request to `main` and manual dispatch, a `test` job SHALL install `requirements-dev.lock` with hash checking on Python 3.12, byte-compile the repository, run `ruff check .` and `ruff format --check .`, validate the OpenSpec specs, and run `pytest` with no network access to Trane or a collector. The image build SHALL run only after `test` passes.

#### Scenario: Failing test
- **WHEN** a test fails on a pull request
- **THEN** the `test` check fails and no image is built

### Requirement: Multi-architecture build
The build SHALL produce `linux/amd64` and `linux/arm64` images with provenance and an SBOM. Pull request builds SHALL build both without logging in to or pushing to the registry.

#### Scenario: Pull request
- **WHEN** a pull request to `main` builds
- **THEN** both architectures are built and nothing is published

### Requirement: Release tags must match the application version
For a tag ref, the build SHALL fail unless the tag is `v` followed by a semantic version (major, minor and patch without leading zeros, with an optional prerelease) that equals `trane_watchdog.VERSION`. A numeric prerelease identifier with a leading zero SHALL also fail.

#### Scenario: Tag ahead of the code
- **WHEN** tag `v0.2.0` is pushed while `trane_watchdog.VERSION` is `0.1.0`
- **THEN** the build fails before publishing

#### Scenario: Malformed tags
- **WHEN** a tag such as `v0.1`, `v00.1.0` or `v0.1.0-01` is pushed
- **THEN** the build fails

### Requirement: Registry tag policy
Builds pushed to `ghcr.io/mggarofalo/trane-watchdog` SHALL get `sha-<short commit>`, the branch name on branch pushes, the full version on version tags, and `X.Y` and `X` on final versions only (no `X` for `v0.*`). Only a push to `main` SHALL move `latest`. `stable` SHALL move only on a push of a final `vX.Y.0` tag. Manual dispatch SHALL move neither.

#### Scenario: First release
- **WHEN** tag `v0.1.0` matching the application version is pushed
- **THEN** the image is tagged `0.1.0`, `0.1` and `stable`, not `0`, and `latest` is not moved

#### Scenario: Push to main
- **WHEN** a commit is pushed to `main`
- **THEN** the image is tagged `main`, `sha-<commit>` and `latest`, and `stable` is not moved

#### Scenario: Prerelease
- **WHEN** tag `v0.2.0-rc.0` is pushed
- **THEN** `stable` and `latest` are not moved

### Requirement: Publishing is serialised
Pushes to `main` SHALL publish in their own concurrency group, and every other publishing build SHALL share a second group. A running publish job SHALL NOT be cancelled.

#### Scenario: Branch push while a main build waits
- **WHEN** a `main` publish is pending behind a running branch build and another branch is pushed
- **THEN** the pending `main` publish still runs and moves `latest`

### Requirement: Published image smoke test
After pushing, CI SHALL run the `sha-<commit>` image with no configuration and fail unless the output contains `TRANE_USERNAME is required`.

#### Scenario: Entrypoint broken
- **WHEN** the image crashes on start for an unrelated reason
- **THEN** the smoke test fails the build

### Requirement: OpenSpec check on every pull request
The `OpenSpec` workflow SHALL run a job named `OpenSpec strict validate` on every pull request and every push to `main`, with no path filter, that runs `openspec validate --all --strict --no-interactive` with the CLI pinned to one version and its telemetry turned off (`OPENSPEC_TELEMETRY=0`, `DO_NOT_TRACK=1`). A strict-mode error or warning in any spec or change SHALL fail it.

#### Scenario: Pull request that changes no spec
- **WHEN** a pull request to `main` changes only `trane_watchdog/poller.py`
- **THEN** `OpenSpec strict validate` still runs and reports a result

#### Scenario: Invalid delta
- **WHEN** a pull request adds a change whose delta spec has a requirement with no scenario
- **THEN** `OpenSpec strict validate` fails
