"""Builders for snapshots used across tests."""

from trane_watchdog.snapshot import Hold, Snapshot, SystemState, ZoneMode, ZoneSnapshot


def zone(name="Bedroom", **overrides) -> ZoneSnapshot:
    values = dict(
        name=name,
        temperature=67.0,
        heat_setpoint=66.0,
        cool_setpoint=78.0,
        mode=ZoneMode.HEAT,
        hold=Hold.SCHEDULE,
        calling=False,
    )
    values.update(overrides)
    return ZoneSnapshot(**values)


def snapshot(zones=None, **overrides) -> Snapshot:
    values = dict(
        system_state=SystemState.IDLE,
        outdoor_temperature=45.0,
        indoor_humidity=0.4,
        compressor_speed=0.0,
        zones=tuple(zones)
        if zones is not None
        else (
            zone("Living Room", mode=ZoneMode.AUTO, temperature=69.0, heat_setpoint=68.0),
            zone("Bedroom"),
            zone("Basement", mode=ZoneMode.AUTO, temperature=63.0, heat_setpoint=62.0),
        ),
    )
    values.update(overrides)
    return Snapshot(**values)
