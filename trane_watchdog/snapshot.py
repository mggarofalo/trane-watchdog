"""What one successful read of the house says, in closed values only.

Nothing here knows about the Trane API or OpenTelemetry. The Trane client
builds snapshots; the poller keeps the latest; telemetry reads it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ZoneMode(StrEnum):
    AUTO = "auto"
    HEAT = "heat"
    COOL = "cool"
    OFF = "off"
    OTHER = "other"


class Hold(StrEnum):
    SCHEDULE = "schedule"
    HOLD = "hold"
    OTHER = "other"


class SystemState(StrEnum):
    HEATING = "heating"
    COOLING = "cooling"
    WAITING = "waiting"
    IDLE = "idle"
    OFF = "off"
    OFFLINE = "offline"
    OTHER = "other"


@dataclass(frozen=True)
class ZoneSnapshot:
    name: str
    temperature: float
    heat_setpoint: float
    cool_setpoint: float
    mode: ZoneMode
    hold: Hold
    calling: bool


@dataclass(frozen=True)
class Snapshot:
    system_state: SystemState
    # None when Trane doesn't report the value; telemetry then emits no series.
    outdoor_temperature: float | None
    indoor_humidity: float | None
    compressor_speed: float | None
    zones: tuple[ZoneSnapshot, ...]


@dataclass(frozen=True)
class Read:
    """The outcome of one successful read of the house."""

    snapshot: Snapshot
    # False when Trane answered 304 Not Modified.
    modified: bool


@dataclass(frozen=True)
class Change:
    """One difference between consecutive snapshots, for the change log."""

    field: str
    old: object
    new: object
    zone: str | None = None


_ZONE_FIELDS = ("mode", "hold", "calling", "heat_setpoint", "cool_setpoint")


def changes(old: Snapshot | None, new: Snapshot) -> list[Change]:
    """List what changed from old to new. Nothing is reported for the first snapshot."""
    if old is None:
        return []
    found: list[Change] = []
    if old.system_state != new.system_state:
        found.append(Change("system_state", str(old.system_state), str(new.system_state)))
    old_zones = {zone.name: zone for zone in old.zones}
    for zone in new.zones:
        before = old_zones.get(zone.name)
        if before is None:
            continue
        for attr in _ZONE_FIELDS:
            was, now = getattr(before, attr), getattr(zone, attr)
            if was != now:
                found.append(Change(attr, _plain(was), _plain(now), zone=zone.name))
    return found


def _plain(value: object) -> object:
    return str(value) if isinstance(value, StrEnum) else value
