"""Read and validate the environment before anything signs in."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

PLACEHOLDER = "CHANGE_ME"
DEFAULT_POLL_INTERVAL = 120
MIN_POLL_INTERVAL = 60
DEFAULT_DATA_DIR = "/data"

# Checked in this order, so the first message names the first problem.
REQUIRED = (
    "TRANE_USERNAME",
    "TRANE_PASSWORD",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_HEADERS",
)


class ConfigError(Exception):
    """The environment can't start the watchdog. The message never holds a secret."""


@dataclass(frozen=True)
class Config:
    username: str
    password: str = field(repr=False)
    poll_interval: int
    data_dir: Path

    @property
    def ledger_path(self) -> Path:
        return self.data_dir / "logins.json"

    @property
    def salt_path(self) -> Path:
        return self.data_dir / "login.salt"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "nexia.conf"


def load(env: Mapping[str, str]) -> Config:
    """Build a Config from the environment, or raise ConfigError.

    The OTLP endpoint and headers are only checked here; the OpenTelemetry
    exporter reads them from the environment itself.
    """
    for name in REQUIRED:
        value = env.get(name, "").strip()
        if not value:
            raise ConfigError(f"{name} is required")
        if PLACEHOLDER in value:
            raise ConfigError(f"{name} still holds the {PLACEHOLDER} placeholder")

    return Config(
        username=env["TRANE_USERNAME"].strip(),
        password=env["TRANE_PASSWORD"],
        poll_interval=_poll_interval(env.get("TRANE_POLL_INTERVAL", "").strip()),
        data_dir=Path(env.get("TRANE_DATA_DIR", "").strip() or DEFAULT_DATA_DIR),
    )


def _poll_interval(raw: str) -> int:
    if not raw:
        return DEFAULT_POLL_INTERVAL
    message = f"TRANE_POLL_INTERVAL must be a whole number of seconds, at least {MIN_POLL_INTERVAL}"
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(message) from None
    if value < MIN_POLL_INTERVAL:
        raise ConfigError(message)
    return value
