import asyncio
import copy
import json
from contextlib import asynccontextmanager

import pytest

from tests.conftest import FIXTURES
from tests.helpers import snapshot, zone
from trane_watchdog.login_guard import CredentialsRejected
from trane_watchdog.schedule import GroupInput, Limits, PeriodInput, Range, decode, to_groups
from trane_watchdog.schedule_client import ScheduleClient
from trane_watchdog.schedule_service import (
    MAX_READS_PER_HOUR,
    Envelope,
    PreviewResult,
    ScheduleError,
    ScheduleService,
    WriteResult,
)
from trane_watchdog.schedule_store import ScheduleStore
from trane_watchdog.snapshot import Hold, SystemState
from trane_watchdog.trane_client import NotSignedIn, ScheduleEndpoints, SessionExpired

POLL = "https://www.mynexia.com/backstage/announcements/job"
ZONES = ("Living Room", "Bedroom", "Basement")
SAVED = {"status": "success", "options": {"message": "Schedule saved successfully."}}


def basement_options():
    return json.loads((FIXTURES / "schedule.json").read_text())["options"]


def endpoints(name, index):
    base = "https://www.tranehome.com/mobile/thermostat_schedules"
    return ScheduleEndpoints(
        zone=name,
        read_url=f"{base}/get_active_schedule?device_identifier=0000000001-{index}",
        write_url=f"{base}/set_active_schedule?device_identifier=0000000001-{index}",
        limits=Limits(Range(55, 90), Range(60, 99), 3, 4, 10),
    )


class FakeTrane:
    """Trane's schedule endpoints for the Basement, with scripted write behaviour.

    Only the Basement schedule is a verified sample, so only the Basement holds one.
    """

    def __init__(self):
        self.endpoints = {name: endpoints(name, i) for i, name in enumerate(ZONES, 1)}
        self.wire = basement_options()
        self.posts = []  # (kind, payload)
        self.on_write = "save"
        self.on_read = None  # an exception to raise for reads
        self.read_back = None  # a wire schedule to return after a write
        self._pending = None
        self.events = []

    def schedules(self):
        return self.endpoints

    async def post_json(self, url, payload):
        if url == self.endpoints["Basement"].read_url:
            self.posts.append(("read", payload))
            if self.on_read is not None:
                raise self.on_read
            wire = self.read_back if self.read_back is not None and self._wrote else self.wire
            self._pending = {"status": "success", "options": copy.deepcopy(wire)}
        elif url == self.endpoints["Basement"].write_url:
            self.posts.append(("write", copy.deepcopy(payload)))
            self.events.append("POST")
            self._wrote = True
            if self.on_write == "expired":
                raise SessionExpired("HTTP 302 on a schedule request")
            if self.on_write == "declined":
                self._pending = {"status": "error", "options": {}}
            elif self.on_write == "timeout":
                self._pending = None
            else:
                self.wire = copy.deepcopy(payload)
                self._pending = SAVED
        else:
            raise AssertionError(f"no fake schedule for {url}")
        return {"success": True, "result": {"polling_path": POLL}}

    async def get_json(self, url):
        assert url == POLL
        return self._pending

    _wrote = False

    def writes(self):
        return [p for kind, p in self.posts if kind == "write"]


class FakeClient:
    def __init__(self, trane):
        self.trane = trane
        self.refuse = None

    @asynccontextmanager
    async def cloud(self):
        if self.refuse is not None:
            raise self.refuse
        yield self.trane


class FakePoller:
    def __init__(self):
        self.snapshot = snapshot()
        self.fresh = True

    def fresh_snapshot(self):
        return self.snapshot if self.fresh else None


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, title, body):
        self.sent.append((title, body))


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeTime:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


class Harness:
    def __init__(self, tmp_path, write_zones=("Basement",)):
        self.trane = FakeTrane()
        self.client = FakeClient(self.trane)
        self.poller = FakePoller()
        self.clock = Clock()
        self.store = ScheduleStore(tmp_path, self.clock)
        self.notifier = FakeNotifier()
        self.data = tmp_path
        fake_time = FakeTime()
        self.service = ScheduleService(
            self.client,
            self.poller,
            self.store,
            self.notifier,
            Envelope(frozenset(write_zones), Range(60, 74), Range(72, 85)),
            clock=self.clock,
            schedule_client=lambda r: ScheduleClient(
                r, sleep=fake_time.sleep, clock=fake_time.clock
            ),
        )

    def run(self, coro):
        return asyncio.run(coro)

    def get(self, name="Basement"):
        return self.run(self.service.get_schedule(name))

    def apply(self, groups, base_version, name="Basement", reason="owner asked"):
        return self.run(self.service.apply(name, groups, base_version, reason))

    def audit(self, phase="result"):
        """Audit lines; result lines only unless phase is None."""
        path = self.data / "schedule-audit.jsonl"
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        return [e for e in lines if phase is None or e.get("phase") == phase]


def as_input(groups):
    return [GroupInput(g["days"], [PeriodInput(**p) for p in g["periods"]]) for g in groups]


def away_heat(view, heat):
    """The owner's request: Away heat to `heat` on every day."""
    groups = copy.deepcopy(view.groups)
    for group in groups:
        for period in group["periods"]:
            if period["name"] == "Away":
                period["heat"] = heat
    return as_input(groups)


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


# --- get and preview ---------------------------------------------------------


def test_get_schedule(h):
    view = h.get()
    assert view.zone == "Basement"
    assert view.writable is True
    assert view.hold == "schedule"
    assert view.limits == {
        "heat": [60, 74],
        "cool": [72, 85],
        "min_gap": 3,
        "max_periods": 4,
        "name_len": 10,
    }
    assert view.groups == to_groups(decode(basement_options()).week)
    assert view.version.startswith("sha256:")


def test_unknown_zone_lists_zones(h):
    with pytest.raises(ScheduleError, match="Living Room, Bedroom, Basement"):
        h.get("Attic")


def test_zone_outside_write_list_is_not_writable(tmp_path):
    h = Harness(tmp_path, write_zones=())
    view = h.get()
    assert view.writable is False
    assert "TRANE_SCHEDULE_WRITE_ZONES" in view.unwritable_reason


def test_preview_ready_with_diff_and_no_write(h):
    view = h.get()
    preview = h.run(h.service.preview("Basement", away_heat(view, 63), view.version))
    assert preview.result is PreviewResult.READY
    assert preview.diff == ["SUN,MON,TUE,WED,THU,FRI,SAT: Away 08:00 62/85 -> 08:00 63/85"]
    assert h.trane.writes() == []


def test_preview_conflict_and_unchanged(h):
    view = h.get()
    unchanged = h.run(h.service.preview("Basement", as_input(view.groups), view.version))
    assert unchanged.result is PreviewResult.UNCHANGED
    conflict = h.run(h.service.preview("Basement", away_heat(view, 63), "sha256:old"))
    assert conflict.result is PreviewResult.CONFLICT


def test_preview_lists_every_error(h):
    view = h.get()
    groups = copy.deepcopy(view.groups)
    groups[0]["periods"][1]["start"] = "07:10"
    groups[0]["periods"][2].update(heat=72, cool=74)
    preview = h.run(h.service.preview("Basement", as_input(groups), view.version))
    assert preview.result is PreviewResult.REJECTED
    assert len(preview.errors) == 2


def test_hold_warning(h):
    h.poller.snapshot = snapshot(
        zones=[zone("Living Room"), zone("Bedroom"), zone("Basement", hold=Hold.HOLD)]
    )
    view = h.get()
    preview = h.run(h.service.preview("Basement", away_heat(view, 63), view.version))
    assert preview.warnings and "holding a temperature" in preview.warnings[0]


# --- apply -------------------------------------------------------------------


def test_apply_writes_snapshots_audits_and_notifies(h):
    view = h.get()
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.APPLIED
    [written] = h.trane.writes()
    assert written["days"][1]["periods"][1] == {
        "name": "Away",
        "time": 480,
        "value": {"cool": 85, "heat": 63},
    }
    assert outcome.version != view.version
    snapshot_file = h.data / "schedules" / "basement" / f"{outcome.snapshot_id}.json"
    assert json.loads(snapshot_file.read_text())["before"] == basement_options()
    [entry] = h.audit()
    assert (
        entry["result"] == "applied"
        and entry["posted"] is True
        and entry["reason"] == "owner asked"
    )
    [(title, body)] = h.notifier.sent
    assert title == "Basement schedule apply: applied"
    assert "Away 08:00 62/85 -> 08:00 63/85" in body and outcome.snapshot_id in body
    assert h.service.counts[WriteResult.APPLIED] == 1


def test_snapshot_is_durable_before_the_post(h, monkeypatch):
    view = h.get()
    seen = []
    original = h.trane.post_json

    async def spy(url, payload):
        if "set_active" in url:
            seen.append(list((h.data / "schedules" / "basement").glob("*.json")))
        return await original(url, payload)

    monkeypatch.setattr(h.trane, "post_json", spy)
    h.apply(away_heat(view, 63), view.version)
    assert len(seen) == 1 and len(seen[0]) == 1


def test_stale_base_version_is_conflict(h):
    view = h.get()
    h.trane.wire["days"][0]["periods"][0]["value"]["heat"] = 69  # owner edits in the app
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.CONFLICT
    assert h.trane.writes() == []
    assert h.notifier.sent == []


def test_unchanged_sends_nothing(h):
    view = h.get()
    outcome = h.apply(as_input(view.groups), view.version)
    assert outcome.result is WriteResult.UNCHANGED
    assert h.trane.writes() == []


def test_out_of_envelope_is_rejected(h):
    view = h.get()
    outcome = h.apply(away_heat(view, 76), view.version)
    assert outcome.result is WriteResult.REJECTED
    assert any("heat 76 is outside 60-74" in e for e in outcome.errors)
    assert h.trane.writes() == []
    assert h.audit()[0]["result"] == "rejected"


def test_zone_outside_write_list_is_refused(tmp_path):
    h = Harness(tmp_path, write_zones=("Basement",))
    outcome = h.run(h.service.apply("Bedroom", [], "sha256:x", "r"))
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.posts == []


def test_kill_switch_refuses_without_restart(h):
    view = h.get()
    (h.data / "writes-disabled").touch()
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert "writes-disabled" in outcome.detail
    assert h.trane.writes() == []
    (h.data / "writes-disabled").unlink()
    assert h.apply(away_heat(view, 63), view.version).result is WriteResult.APPLIED


@pytest.mark.parametrize("state", ["offline", "stale"])
def test_offline_or_stale_is_refused_without_contacting_trane(h, state):
    view = h.get()
    reads = len(h.trane.posts)
    if state == "offline":
        h.poller.snapshot = snapshot(system_state=SystemState.OFFLINE)
    else:
        h.poller.fresh = False
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert len(h.trane.posts) == reads


@pytest.mark.parametrize("refusal", [CredentialsRejected("latched"), NotSignedIn("no session yet")])
def test_guard_or_no_session_is_refused(h, refusal):
    view = h.get()
    h.client.refuse = refusal
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.writes() == []


def test_session_expired_on_read_is_refused(h):
    view = h.get()
    h.trane.on_read = SessionExpired("HTTP 302 on a schedule request")
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert "session expired" in outcome.detail


def test_there_is_no_daily_write_limit(h):
    for heat in range(63, 71):
        view = h.get()
        assert h.apply(away_heat(view, heat), view.version).result is WriteResult.APPLIED
    assert len(h.trane.writes()) == 8


def test_read_back_mismatch_is_unknown_and_not_retried(h):
    view = h.get()
    h.trane.read_back = basement_options()  # Trane says saved, but nothing changed
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.UNKNOWN
    assert "read-back differs" in outcome.detail
    assert len(h.trane.writes()) == 1
    assert h.notifier.sent


def test_polling_timeout_is_unknown_and_not_retried(h):
    view = h.get()
    h.trane.on_write = "timeout"
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.UNKNOWN
    assert len(h.trane.writes()) == 1


def test_declined_write_is_failed(h):
    view = h.get()
    h.trane.on_write = "declined"
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.FAILED
    assert h.audit()[-1]["posted"] is True


def test_session_expired_on_write_is_refused(h):
    view = h.get()
    h.trane.on_write = "expired"
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    lines = [(e["phase"], e["posted"]) for e in h.audit(phase=None)]
    assert lines == [("sending", True), ("result", False)]


def test_sending_line_precedes_the_post_and_stays_if_the_process_dies(h, monkeypatch):
    view = h.get()
    seen = []
    original = h.trane.post_json

    async def die_on_write(url, payload):
        if "set_active" in url:
            seen.append([e["phase"] for e in h.audit(phase=None)])
            raise SystemExit("process killed")
        return await original(url, payload)

    monkeypatch.setattr(h.trane, "post_json", die_on_write)
    with pytest.raises(SystemExit):
        h.apply(away_heat(view, 63), view.version)
    assert seen == [["sending"]]
    assert [e["phase"] for e in h.audit(phase=None)] == ["sending"]


def test_kill_switch_touched_during_the_read_stops_the_post(h, monkeypatch):
    view = h.get()
    original = h.trane.post_json

    async def touch_during_read(url, payload):
        if "get_active" in url:
            (h.data / "writes-disabled").touch()
        return await original(url, payload)

    monkeypatch.setattr(h.trane, "post_json", touch_during_read)
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.writes() == []


def test_audit_failure_before_post_refuses(h, monkeypatch):
    view = h.get()

    def broken(entry):
        raise OSError("disk full")

    monkeypatch.setattr(h.store, "append_audit", broken)
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.writes() == []


def test_cancelled_caller_does_not_stop_the_write(h):
    view = h.get()
    groups = away_heat(view, 63)

    async def go():
        call = asyncio.create_task(h.service.apply("Basement", groups, view.version, "r"))
        await asyncio.sleep(0)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        # The write goes on to the end on its own.
        for _ in range(50):
            await asyncio.sleep(0)

    asyncio.run(go())
    assert len(h.trane.writes()) == 1
    assert h.audit()[-1]["result"] == "applied"
    assert h.notifier.sent


def test_snapshot_failure_is_refused_without_post(h, monkeypatch):
    view = h.get()

    def broken(*args):
        raise OSError("disk full")

    monkeypatch.setattr(h.store, "save_snapshot", broken)
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.writes() == []


def test_unknown_wire_key_is_refused(h):
    h.trane.wire["days"][0]["periods"][0]["fan"] = "auto"
    view = h.get()
    assert view.writable is False
    outcome = h.apply(away_heat(view, 63), view.version)
    assert outcome.result is WriteResult.REFUSED
    assert h.trane.writes() == []


def test_read_cap(h):
    for _ in range(MAX_READS_PER_HOUR):
        h.get()
    with pytest.raises(ScheduleError, match="30 schedule reads"):
        h.get()
    h.clock.now += 3600
    h.get()


def test_read_back_is_never_refused_by_the_read_cap(h):
    for _ in range(MAX_READS_PER_HOUR - 2):
        h.get()
    view = h.get()  # the 29th read
    outcome = h.apply(away_heat(view, 63), view.version)  # re-read is the 30th
    assert outcome.result is WriteResult.APPLIED
    assert [kind for kind, _ in h.trane.posts][-3:] == ["read", "write", "read"]
    with pytest.raises(ScheduleError, match="30 schedule reads"):
        h.get()


# --- revert ------------------------------------------------------------------


def test_revert_latest_write(h):
    view = h.get()
    applied = h.apply(away_heat(view, 63), view.version)
    outcome = h.run(h.service.revert("Basement", None))
    assert outcome.result is WriteResult.APPLIED
    assert h.trane.wire == basement_options()
    assert outcome.version == view.version
    assert outcome.diff == ["SUN,MON,TUE,WED,THU,FRI,SAT: Away 08:00 63/85 -> 08:00 62/85"]
    assert outcome.snapshot_id != applied.snapshot_id
    assert [e["tool"] for e in h.audit()] == ["apply", "revert"]


def test_revert_after_outside_edit_is_conflict(h):
    view = h.get()
    h.apply(away_heat(view, 63), view.version)
    h.trane.wire["days"][3]["periods"][0]["value"]["heat"] = 68  # owner edits in the app
    outcome = h.run(h.service.revert("Basement", None))
    assert outcome.result is WriteResult.CONFLICT
    assert len(h.trane.writes()) == 1


def test_revert_skips_the_envelope(h):
    # The owner set Away heat to 58 in the app: inside the device limits,
    # below the envelope's 60.
    for day in h.trane.wire["days"]:
        for period in day["periods"]:
            if period["name"] == "Away":
                period["value"]["heat"] = 58
    before = copy.deepcopy(h.trane.wire)
    view = h.get()
    assert h.apply(away_heat(view, 63), view.version).result is WriteResult.APPLIED
    outcome = h.run(h.service.revert("Basement", None))
    assert outcome.result is WriteResult.APPLIED
    assert h.trane.wire == before


def test_revert_honours_the_kill_switch(h):
    view = h.get()
    h.apply(away_heat(view, 63), view.version)
    (h.data / "writes-disabled").touch()
    assert h.run(h.service.revert("Basement", None)).result is WriteResult.REFUSED


def test_revert_unknown_snapshot(h):
    with pytest.raises(ScheduleError, match="no snapshots"):
        h.run(h.service.revert("Basement", None))
