"""Read and validate the environment before anything signs in."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from yarl import URL

from .schedule import Range

PLACEHOLDER = "CHANGE_ME"
DEFAULT_POLL_INTERVAL = 120
MIN_POLL_INTERVAL = 60
DEFAULT_DATA_DIR = "/data"
MIN_TOKEN_LENGTH = 32
DEFAULT_HEAT_RANGE = Range(60, 74)
# Covers the owner's Away cool setpoint of 85.
DEFAULT_COOL_RANGE = Range(72, 85)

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
    # Agent access: off (nothing listens) while the token is None.
    mcp_token: str | None = field(default=None, repr=False)
    mcp_allowed_hosts: tuple[str, ...] = ()
    write_zones: frozenset[str] = frozenset()
    heat_range: Range = DEFAULT_HEAT_RANGE
    cool_range: Range = DEFAULT_COOL_RANGE
    # The topic URL is the topic's only secret.
    ntfy_url: str | None = field(default=None, repr=False)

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

    token = env.get("TRANE_MCP_TOKEN", "").strip() or None
    hosts = _list(env.get("TRANE_MCP_ALLOWED_HOSTS", ""))
    if token is not None:
        if PLACEHOLDER in token:
            raise ConfigError(f"TRANE_MCP_TOKEN still holds the {PLACEHOLDER} placeholder")
        if len(token) < MIN_TOKEN_LENGTH:
            raise ConfigError(f"TRANE_MCP_TOKEN must be at least {MIN_TOKEN_LENGTH} characters")
        if not hosts:
            raise ConfigError("TRANE_MCP_ALLOWED_HOSTS is required with TRANE_MCP_TOKEN")
    write_zones = frozenset(_list(env.get("TRANE_SCHEDULE_WRITE_ZONES", "")))
    ntfy_url = _ntfy_url(env.get("TRANE_NTFY_URL", "").strip())
    if write_zones:
        if token is None:
            raise ConfigError("TRANE_MCP_TOKEN is required with TRANE_SCHEDULE_WRITE_ZONES")
        if ntfy_url is None:
            raise ConfigError("TRANE_NTFY_URL is required with TRANE_SCHEDULE_WRITE_ZONES")

    return Config(
        username=env["TRANE_USERNAME"].strip(),
        password=env["TRANE_PASSWORD"],
        poll_interval=_poll_interval(env.get("TRANE_POLL_INTERVAL", "").strip()),
        data_dir=Path(env.get("TRANE_DATA_DIR", "").strip() or DEFAULT_DATA_DIR),
        mcp_token=token,
        mcp_allowed_hosts=tuple(hosts),
        write_zones=write_zones,
        heat_range=_range("TRANE_SCHEDULE_HEAT_RANGE", env, DEFAULT_HEAT_RANGE),
        cool_range=_range("TRANE_SCHEDULE_COOL_RANGE", env, DEFAULT_COOL_RANGE),
        ntfy_url=ntfy_url,
    )


def _list(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _range(name: str, env: Mapping[str, str], default: Range) -> Range:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    message = f"{name} must be <low>-<high> in whole degrees F, low not above high"
    low, sep, high = raw.partition("-")
    if not (sep and low.strip().isdigit() and high.strip().isdigit()):
        raise ConfigError(message)
    value = Range(int(low), int(high))
    if value.low > value.high:
        raise ConfigError(message)
    return value


def _ntfy_url(raw: str) -> str | None:
    if not raw:
        return None
    try:
        url = URL(raw)
    except ValueError:
        url = None
    if url is None or url.scheme not in ("http", "https") or not url.host:
        # The URL holds the topic, so it isn't repeated in the message.
        raise ConfigError("TRANE_NTFY_URL must be an http or https URL")
    return raw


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
