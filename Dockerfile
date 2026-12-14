# syntax=docker/dockerfile:1

FROM python:3.12-alpine

WORKDIR /app

# Hash-checked, prebuilt wheels only: a tampered or missing wheel fails the
# build instead of compiling something unreviewed. Every compiled dependency
# publishes musllinux wheels for x86_64 and aarch64.
COPY requirements.lock ./
RUN PIP_ROOT_USER_ACTION=ignore pip install --no-cache-dir --disable-pip-version-check \
        --require-hashes --only-binary :all: -r requirements.lock \
    && rm requirements.lock

COPY trane_watchdog/ ./trane_watchdog/

# Run unprivileged. The watchdog makes outbound HTTPS requests, writes small
# files under /data (sign-in ledger, device UUID, schedule snapshots and
# audit), and, only when TRANE_MCP_TOKEN is set, listens on 8787 for agents.
RUN adduser -D -u 10001 watchdog \
    && mkdir -p /data \
    && chown watchdog:watchdog /data

USER watchdog

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TRANE_DATA_DIR=/data

# The sign-in ledger lives here, so sign-in spacing and the rejection latch
# survive restarts.
VOLUME ["/data"]

# Agent access (MCP over HTTP). Nothing listens unless TRANE_MCP_TOKEN is set.
EXPOSE 8787

# No HEALTHCHECK: a stuck poll loop shows up in Grafana as
# trane_poll_last_success_timestamp_seconds falling behind.
ENTRYPOINT ["python3", "-m", "trane_watchdog"]
