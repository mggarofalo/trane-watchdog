import asyncio
import io
import logging
from pathlib import Path

import pytest

from tests.conftest import (
    SESSION_OK,
    SIGN_IN_OK,
    FakeSession,
    feature,
    house_doc,
    thermostat_of,
)
from trane_watchdog import logs
from trane_watchdog.config import Config
from trane_watchdog.login_guard import (
    SPACING_SECONDS,
    CredentialsRejected,
    LoginGuard,
    LoginTooSoon,
)
from trane_watchdog.snapshot import Hold, SystemState, ZoneMode
from trane_watchdog.trane_client import (
    GuardedNexiaHome,
    NotSignedIn,
    SnapshotMapper,
    TraneClient,
    UnsupportedHouse,
)

SIGN_IN = "/mobile/accounts/sign_in"
SESSION = "/mobile/session"
HOUSE = "/mobile/houses/1"


PASSWORD = "pw-never-logged-7f3a"


def config(tmp_path: Path, password: str = PASSWORD) -> Config:
    return Config(
        username="owner@example.invalid", password=password, poll_interval=120, data_dir=tmp_path
    )


def map_doc(doc, mapper=None):
    """Load a house document into a real NexiaHome without any network, then map it."""

    async def go():
        home = GuardedNexiaHome(FakeSession({}), config(Path("/nonexistent")), guard=None)
        home.update_from_json(doc)
        return (mapper or SnapshotMapper()).map(home)

    return asyncio.run(go())


# --- mapping ---------------------------------------------------------------


def test_owner_idle_system():
    snap = map_doc(house_doc())
    assert snap.system_state is SystemState.IDLE
    assert snap.outdoor_temperature == 45.0
    assert snap.indoor_humidity == pytest.approx(0.4)
    assert snap.compressor_speed == 0.0
    assert [z.name for z in snap.zones] == ["Living Room", "Bedroom", "Basement"]
    assert [z.mode for z in snap.zones] == [ZoneMode.AUTO, ZoneMode.HEAT, ZoneMode.AUTO]
    assert all(z.hold is Hold.SCHEDULE for z in snap.zones)
    assert not any(z.calling for z in snap.zones)
    bedroom = snap.zones[1]
    assert (bedroom.temperature, bedroom.heat_setpoint, bedroom.cool_setpoint) == (67, 66, 78)


def set_status(doc, status):
    feature(thermostat_of(doc)["features"], "thermostat")["status"] = status
    return doc


def test_not_connected_is_offline():
    assert map_doc(set_status(house_doc(), "NOT CONNECTED")).system_state is SystemState.OFFLINE


@pytest.mark.parametrize(
    ("raw", "state"),
    [
        ("Heating", SystemState.HEATING),
        ("Cooling", SystemState.COOLING),
        ("Waiting...", SystemState.WAITING),
        ("System Off", SystemState.OFF),
    ],
)
def test_known_statuses(raw, state):
    assert map_doc(set_status(house_doc(), raw)).system_state is state


def test_unknown_status_is_other_and_warned_once(caplog):
    mapper = SnapshotMapper()
    with caplog.at_level(logging.WARNING, logger="trane_watchdog"):
        first = map_doc(set_status(house_doc(), "Defrosting"), mapper)
        second = map_doc(set_status(house_doc(), "Defrosting"), mapper)
    assert first.system_state is SystemState.OTHER
    assert second.system_state is SystemState.OTHER
    warnings = [r for r in caplog.records if getattr(r, "event", None) == "unknown_value"]
    assert len(warnings) == 1
    assert warnings[0].raw == "Defrosting"


def test_unknown_mode_is_other():
    doc = house_doc()
    zone = thermostat_of(doc)["zones"][0]
    feature(zone["features"], "thermostat_mode")["value"] = "emergency"
    assert map_doc(doc).zones[0].mode is ZoneMode.OTHER


def test_permanent_hold():
    doc = house_doc()
    run_mode = feature(thermostat_of(doc)["zones"][1]["features"], "thermostat_run_mode")
    run_mode.update(value="hold", display_value="Hold Temp")
    snap = map_doc(doc)
    assert snap.zones[1].hold is Hold.HOLD
    assert snap.zones[0].hold is Hold.SCHEDULE


def test_calling_zone():
    doc = house_doc()
    thermostat_of(doc)["zones"][2]["zone_status"] = "heating"
    assert [z.calling for z in map_doc(doc).zones] == [False, False, True]


def test_humidity_unavailable():
    doc = house_doc()
    thermostat_of(doc)["indoor_humidity"] = "--"
    assert map_doc(doc).indoor_humidity is None


def test_celsius_is_unsupported():
    doc = house_doc()
    feature(thermostat_of(doc)["features"], "thermostat")["scale"] = "c"
    with pytest.raises(UnsupportedHouse, match="unit"):
        map_doc(doc)


def test_two_thermostats_are_unsupported():
    doc = house_doc()
    items = doc["result"]["_links"]["child"][0]["data"]["items"]
    second = dict(thermostat_of(doc), id="0000000002")
    items.append(second)
    with pytest.raises(UnsupportedHouse, match="one thermostat"):
        map_doc(doc)


# --- reads and sign-in through the real library code -------------------------


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def make_guard(tmp_path, clock, password=PASSWORD):
    cfg = config(tmp_path, password)
    return LoginGuard(cfg.ledger_path, cfg.salt_path, cfg.username, cfg.password, clock)


def run_client(tmp_path, routes, polls=1, password=PASSWORD, clock=None, advance=SPACING_SECONDS):
    """Run `polls` reads in one process against a fake session.

    The guard's clock moves `advance` seconds between polls. Returns
    (results, session, guard).
    """
    session = FakeSession(routes)
    clock = clock or Clock()
    guard = make_guard(tmp_path, clock, password)

    async def go():
        home = GuardedNexiaHome(session, config(tmp_path, password), guard)
        client = TraneClient(home, guard)
        results = []
        for _ in range(polls):
            try:
                results.append(await client.read())
            except Exception as exc:  # noqa: BLE001
                results.append(exc)
            clock.now += advance
        return results

    return asyncio.run(go()), session, guard


def test_first_read_signs_in_once_and_records_it(tmp_path):
    results, session, guard = run_client(
        tmp_path,
        {
            SIGN_IN: [(200, SIGN_IN_OK)],
            SESSION: [(200, SESSION_OK)],
            HOUSE: [(200, house_doc(), '"v1"'), (304, None)],
        },
        polls=2,
    )
    assert results[0].modified is True
    assert results[0].snapshot.system_state is SystemState.IDLE
    assert results[1].modified is False
    assert session.count(SIGN_IN) == 1
    assert guard.totals() == {"ok": 1, "rejected": 0, "error": 0}
    assert (tmp_path / "nexia.conf").exists()


def test_redirect_sign_in_goes_through_the_ledger(tmp_path):
    results, session, guard = run_client(
        tmp_path,
        {
            SIGN_IN: [(200, SIGN_IN_OK), (200, SIGN_IN_OK)],
            SESSION: [(200, SESSION_OK)],
            HOUSE: [(200, house_doc()), (302, None), (200, house_doc())],
        },
        polls=2,
    )
    assert all(not isinstance(r, Exception) for r in results)
    assert session.count(SIGN_IN) == 2
    assert guard.totals()["ok"] == 2


def test_redirect_too_soon_after_sign_in_is_refused(tmp_path):
    results, session, guard = run_client(
        tmp_path,
        {
            SIGN_IN: [(200, SIGN_IN_OK)],
            SESSION: [(200, SESSION_OK)],
            HOUSE: [(200, house_doc()), (302, None)],
        },
        polls=2,
        advance=60,
    )
    assert isinstance(results[1], LoginTooSoon)
    assert session.count(SIGN_IN) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 429])
def test_rejected_sign_in_latches(tmp_path, status):
    results, session, guard = run_client(tmp_path, {SIGN_IN: [(status, None)]}, polls=3)
    assert all(isinstance(r, CredentialsRejected) for r in results)
    assert session.count(SIGN_IN) == 1
    assert guard.blocked()
    assert guard.totals() == {"ok": 0, "rejected": 1, "error": 0}


def test_unsuccessful_sign_in_body_latches(tmp_path):
    body = {"success": False, "error": "Invalid credentials"}
    results, session, guard = run_client(tmp_path, {SIGN_IN: [(200, body)]}, polls=2)
    assert all(isinstance(r, CredentialsRejected) for r in results)
    assert session.count(SIGN_IN) == 1


def test_latch_survives_restart_and_new_password_gets_one_try(tmp_path):
    clock = Clock()
    run_client(tmp_path, {SIGN_IN: [(401, None)]}, clock=clock)
    # Restart with the same password: nothing is sent.
    results, session, guard = run_client(tmp_path, {}, polls=2, clock=clock)
    assert all(isinstance(r, CredentialsRejected) for r in results)
    assert session.calls == []
    # Restart with a different, also wrong, password: exactly one attempt.
    results, session, _ = run_client(
        tmp_path, {SIGN_IN: [(401, None)]}, polls=3, password="other", clock=clock
    )
    assert session.count(SIGN_IN) == 1
    # Restart with the right password: one attempt, and the latch clears.
    results, session, guard = run_client(
        tmp_path,
        {SIGN_IN: [(200, SIGN_IN_OK)], SESSION: [(200, SESSION_OK)], HOUSE: [(200, house_doc())]},
        password="right",
        clock=clock,
    )
    assert results[0].modified is True
    assert not guard.blocked()
    assert guard.totals() == {"ok": 1, "rejected": 2, "error": 0}


def test_server_error_does_not_latch(tmp_path):
    results, session, guard = run_client(
        tmp_path,
        {
            SIGN_IN: [(503, None), (200, SIGN_IN_OK)],
            SESSION: [(200, SESSION_OK)],
            HOUSE: [(200, house_doc())],
        },
        polls=2,
    )
    assert isinstance(results[0], Exception)
    assert not isinstance(results[0], CredentialsRejected)
    assert results[1].modified is True
    assert not guard.blocked()
    assert guard.totals() == {"ok": 1, "rejected": 0, "error": 1}


def test_server_error_still_respects_spacing(tmp_path):
    results, session, _ = run_client(tmp_path, {SIGN_IN: [(503, None)]}, polls=2, advance=60)
    assert isinstance(results[1], LoginTooSoon)
    assert session.count(SIGN_IN) == 1


def test_read_error_keeps_session(tmp_path):
    results, session, _ = run_client(
        tmp_path,
        {
            SIGN_IN: [(200, SIGN_IN_OK)],
            SESSION: [(200, SESSION_OK)],
            HOUSE: [(500, None), (200, house_doc())],
        },
        polls=2,
    )
    assert isinstance(results[0], Exception)
    assert results[1].modified is True
    assert session.count(SIGN_IN) == 1


def test_unwritable_data_dir_sends_nothing(tmp_path):
    data = tmp_path / "ro"
    data.mkdir()
    data.chmod(0o500)
    try:
        results, session, _ = run_client(data, {})
    finally:
        data.chmod(0o700)
    assert isinstance(results[0], OSError)
    assert session.calls == []


def test_read_without_session_is_not_success(tmp_path, monkeypatch):
    async def no_login(self):
        return None

    monkeypatch.setattr("nexia.home.NexiaHome.login", no_login)
    results, session, _ = run_client(tmp_path, {})
    assert isinstance(results[0], NotSignedIn)
    assert session.calls == []


def test_password_never_logged(tmp_path):
    """Through the production log setup; nexia itself logs the password at DEBUG."""
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    buffer = io.StringIO()
    logs.setup(buffer)
    try:
        run_client(
            tmp_path,
            {
                SIGN_IN: [(503, None), (200, SIGN_IN_OK), (401, None)],
                SESSION: [(200, SESSION_OK)],
                HOUSE: [(200, house_doc()), (302, None)],
            },
            polls=3,
        )
    finally:
        root.handlers[:], level = saved
        root.setLevel(level)
        for name in logs.QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.NOTSET)
    output = buffer.getvalue()
    assert '"event": "sign_in_rejected"' in output
    assert '"event": "signed_in"' in output
    assert PASSWORD not in output


def test_concurrent_reads_never_overlap():
    client = TraneClient(home=None, guard=None)
    active, peak = 0, 0

    async def fake_read():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return "read"

    client._read = fake_read

    async def go():
        return await asyncio.gather(*(client.read() for _ in range(5)))

    assert asyncio.run(go()) == ["read"] * 5
    assert peak == 1
