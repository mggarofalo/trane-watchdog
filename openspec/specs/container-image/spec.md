# container-image Specification

## Purpose

Defines the Docker image that runs the watchdog and the Compose template the
owner copies to deploy it: base image, runtime user, entrypoint, data volume,
contents, and the safe placeholder values in the template.

## Requirements

### Requirement: Image runtime
The image SHALL be built on `python:3.12-alpine`, run as the unprivileged user `watchdog` (UID 10001), and start `python3 -m trane_watchdog`. It SHALL set `TRANE_DATA_DIR=/data` and unbuffered Python output, and declare `/data` as a volume owned by `watchdog`. It SHALL expose port 8787 for agent access and no other port.

#### Scenario: Started without configuration
- **WHEN** the owner runs the image with no environment variables
- **THEN** it prints `TRANE_USERNAME is required` and exits with code 2

### Requirement: Image contents
The image SHALL contain the `trane_watchdog` package and the dependencies pinned in `requirements.lock`, installed with hash checking from prebuilt wheels only. It SHALL NOT contain the tests, fixtures, `.github` tooling, `grafana/` files, docs or the Compose file.

#### Scenario: Dependency tampered with
- **WHEN** a downloaded wheel's hash doesn't match `requirements.lock`
- **THEN** the image build fails

### Requirement: Compose template starts safe
The tracked `compose.yaml` SHALL use image `ghcr.io/mggarofalo/trane-watchdog:0.2`, restart `unless-stopped`, mount `./data` at `/data`, limit JSON logs to 3 files of 10 MB, and publish no ports (agent access and a LAN-bound `ports` example appear only as comments). Every value the owner must supply (`TRANE_USERNAME`, `TRANE_PASSWORD`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`) SHALL be a literal containing `CHANGE_ME`, with no `.env` file or shell interpolation.

#### Scenario: Unedited template
- **WHEN** the owner starts the template without replacing the placeholders
- **THEN** the watchdog exits with code 2 naming the first placeholder, and no sign-in is attempted
