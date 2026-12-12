from tests.helpers import snapshot, zone
from trane_watchdog.snapshot import Change, Hold, SystemState, ZoneMode, changes


def test_first_snapshot_has_no_changes():
    assert changes(None, snapshot()) == []


def test_identical_snapshots():
    assert changes(snapshot(), snapshot()) == []


def test_system_state_change():
    assert changes(snapshot(), snapshot(system_state=SystemState.HEATING)) == [
        Change("system_state", "idle", "heating")
    ]


def test_zone_changes():
    old = snapshot(zones=[zone("Bedroom")])
    new = snapshot(
        zones=[
            zone("Bedroom", heat_setpoint=68.0, mode=ZoneMode.AUTO, hold=Hold.HOLD, calling=True)
        ]
    )
    assert changes(old, new) == [
        Change("mode", "heat", "auto", zone="Bedroom"),
        Change("hold", "schedule", "hold", zone="Bedroom"),
        Change("calling", False, True, zone="Bedroom"),
        Change("heat_setpoint", 66.0, 68.0, zone="Bedroom"),
    ]


def test_new_zone_is_not_a_change():
    assert changes(snapshot(zones=[]), snapshot()) == []
