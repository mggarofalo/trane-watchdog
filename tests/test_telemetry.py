import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from tests.helpers import snapshot, zone
from trane_watchdog import telemetry
from trane_watchdog.login_guard import SPACING_SECONDS, LoginGuard, LoginTooSoon, SignInResult
from trane_watchdog.poller import Poller
from trane_watchdog.schedule_service import WriteResult
from trane_watchdog.snapshot import Hold, Read, SystemState, ZoneMode

ALL_METRICS = {
    "trane_zone_temperature_fahrenheit",
    "trane_zone_setpoint_fahrenheit",
    "trane_zone_mode",
    "trane_zone_calling",
    "trane_zone_hold",
    "trane_system_state",
    "trane_outdoor_temperature_fahrenheit",
    "trane_indoor_humidity_ratio",
    "trane_compressor_speed_ratio",
    "trane_poll_last_success_timestamp_seconds",
    "trane_polls_total",
    "trane_login_blocked",
    "trane_logins_total",
    "trane_schedule_writes_total",
}
HEALTH = {
    "trane_poll_last_success_timestamp_seconds",
    "trane_polls_total",
    "trane_login_blocked",
    "trane_logins_total",
    "trane_schedule_writes_total",
}
ALLOWED_LABELS = {"zone", "kind", "mode", "hold", "state", "result"}


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Reader:
    def __init__(self, snap):
        self.snap = snap

    async def read(self):
        return Read(snapshot=self.snap, modified=True)


class Harness:
    def __init__(self, tmp_path, snap=None):
        import asyncio

        self.clock = Clock()
        self.guard = LoginGuard(
            tmp_path / "logins.json", tmp_path / "login.salt", "owner", "pw", self.clock
        )
        self.poller = Poller(Reader(snap or snapshot()), 120, clock=self.clock)
        self.reader = InMemoryMetricReader()
        self.provider = telemetry.meter_provider([self.reader])
        self.writes = dict.fromkeys(WriteResult, 0)
        telemetry.register(self.provider.get_meter("test"), self.poller, self.guard, self.writes)
        self.poll = lambda: asyncio.run(self.poller.poll_once())

    def collect(self):
        data = self.reader.get_metrics_data()
        out = {}
        for rm in data.resource_metrics:
            self.resource = dict(rm.resource.attributes)
            for sm in rm.scope_metrics:
                for metric in sm.metrics:
                    out[metric.name] = metric
        return out

    def points(self, name):
        metric = self.collect().get(name)
        if metric is None:
            return {}
        return {tuple(sorted(p.attributes.items())): p.value for p in metric.data.data_points}


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.provider.shutdown()


def test_names_units_and_labels(h):
    h.poll()
    metrics = h.collect()
    assert set(metrics) == ALL_METRICS
    for metric in metrics.values():
        assert metric.unit == ""
        for point in metric.data.data_points:
            assert set(point.attributes) <= ALLOWED_LABELS


def test_resource(h):
    h.collect()
    assert h.resource["service.name"] == "trane-watchdog"
    assert h.resource["service.instance.id"] == "homelab"


def test_zone_series(h):
    h.poll()
    assert len(h.points("trane_zone_temperature_fahrenheit")) == 3
    setpoints = h.points("trane_zone_setpoint_fahrenheit")
    assert len(setpoints) == 6
    assert setpoints[(("kind", "heat"), ("zone", "Bedroom"))] == 66.0
    assert h.points("trane_zone_calling")[(("zone", "Bedroom"),)] == 0


def test_state_sets(h):
    h.poll()
    modes = h.points("trane_zone_mode")
    bedroom = {dict(k)["mode"]: v for k, v in modes.items() if dict(k)["zone"] == "Bedroom"}
    assert bedroom == {m.value: int(m is ZoneMode.HEAT) for m in ZoneMode}
    holds = h.points("trane_zone_hold")
    assert len(holds) == 3 * len(Hold)
    states = {dict(k)["state"]: v for k, v in h.points("trane_system_state").items()}
    assert states == {s.value: int(s is SystemState.IDLE) for s in SystemState}


def test_other_mode_label(tmp_path):
    harness = Harness(tmp_path, snapshot(zones=[zone("Bedroom", mode=ZoneMode.OTHER)]))
    harness.poll()
    modes = harness.points("trane_zone_mode")
    assert modes[(("mode", "other"), ("zone", "Bedroom"))] == 1
    harness.provider.shutdown()


def test_system_values_and_missing_humidity(tmp_path):
    harness = Harness(tmp_path, snapshot(indoor_humidity=None))
    harness.poll()
    assert harness.points("trane_outdoor_temperature_fahrenheit") == {(): 45.0}
    assert harness.points("trane_compressor_speed_ratio") == {(): 0.0}
    assert harness.points("trane_indoor_humidity_ratio") == {}
    harness.provider.shutdown()


def test_before_first_success_only_health(h):
    metrics = h.collect()
    assert set(metrics) == HEALTH
    assert h.points("trane_poll_last_success_timestamp_seconds") == {(): h.clock.now}
    assert h.points("trane_login_blocked") == {(): 0}
    logins = {dict(k)["result"]: v for k, v in h.points("trane_logins_total").items()}
    assert logins == {"ok": 0, "rejected": 0, "error": 0}


def test_stale_data_stops(h):
    h.poll()
    h.clock.now += 400
    metrics = h.collect()
    assert set(metrics) == HEALTH


def test_polls_counter(h):
    h.poll()
    h.poll()
    polls = {dict(k)["result"]: v for k, v in h.points("trane_polls_total").items()}
    assert polls == {"ok": 2, "not_modified": 0, "error": 0, "auth": 0}
    assert h.collect()["trane_polls_total"].data.is_monotonic


def logins(h):
    return {dict(k)["result"]: v for k, v in h.points("trane_logins_total").items()}


def test_login_counts_by_result(h):
    for result in (SignInResult.OK, SignInResult.ERROR, SignInResult.OK):
        h.guard.acquire()
        h.guard.record(result)
        h.clock.now += SPACING_SECONDS
    assert logins(h) == {"ok": 2, "rejected": 0, "error": 1}
    assert h.collect()["trane_logins_total"].data.is_monotonic
    assert h.points("trane_login_blocked") == {(): 0}


def test_login_count_survives_restart(tmp_path):
    first = Harness(tmp_path)
    for _ in range(3):
        first.guard.acquire()
        first.guard.record(SignInResult.OK)
        first.clock.now += SPACING_SECONDS
    first.provider.shutdown()
    second = Harness(tmp_path)
    second.clock.now = first.clock.now
    second.guard.acquire()
    second.guard.record(SignInResult.OK)
    assert logins(second)["ok"] == 4
    second.provider.shutdown()


def test_spacing_refusal_is_not_blocked(h):
    h.guard.acquire()
    h.guard.record(SignInResult.OK)
    h.clock.now += 100
    try:
        h.guard.acquire()
    except LoginTooSoon:
        pass
    else:
        raise AssertionError("expected LoginTooSoon")
    assert h.points("trane_login_blocked") == {(): 0}


def test_rejection_sets_blocked(h):
    h.guard.acquire()
    h.guard.record(SignInResult.REJECTED)
    assert h.points("trane_login_blocked") == {(): 1}
    assert logins(h)["rejected"] == 1


def test_schedule_writes_counter(h):
    h.writes[WriteResult.APPLIED] += 1
    points = h.points("trane_schedule_writes_total")
    assert points == {(("result", r.value),): int(r is WriteResult.APPLIED) for r in WriteResult}
