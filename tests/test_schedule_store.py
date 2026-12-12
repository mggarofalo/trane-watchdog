import json

import pytest

from trane_watchdog.schedule_store import (
    KEEP_SNAPSHOTS,
    ScheduleStore,
    SnapshotNotFound,
    zone_slug,
)


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_snapshot_round_trip_and_latest(tmp_path):
    clock = Clock()
    store = ScheduleStore(tmp_path, clock)
    first = store.save_snapshot("Living Room", {"a": 1}, "sha256:a", "sha256:b")
    clock.now += 60
    second = store.save_snapshot("Living Room", {"a": 2}, "sha256:b", "sha256:c")
    assert (tmp_path / "schedules" / "living-room" / f"{first}.json").exists()
    latest = store.load_snapshot("Living Room", None)
    assert latest.id == second and latest.before == {"a": 2} and latest.target_version == "sha256:c"
    assert store.load_snapshot("Living Room", first).before == {"a": 1}


def test_same_millisecond_gets_a_new_id(tmp_path):
    store = ScheduleStore(tmp_path, Clock())
    ids = {store.save_snapshot("Basement", {}, "v", "w") for _ in range(3)}
    assert len(ids) == 3


def test_keeps_newest_twenty(tmp_path):
    clock = Clock()
    store = ScheduleStore(tmp_path, clock)
    ids = []
    for _ in range(KEEP_SNAPSHOTS + 5):
        ids.append(store.save_snapshot("Basement", {}, "v", "w"))
        clock.now += 1
    kept = sorted(p.stem for p in (tmp_path / "schedules" / "basement").glob("*.json"))
    assert kept == ids[-KEEP_SNAPSHOTS:]


@pytest.mark.parametrize("snapshot_id", ["../../logins", "x", "20261212T000000000Z"])
def test_bad_or_missing_snapshot_ids(tmp_path, snapshot_id):
    store = ScheduleStore(tmp_path, Clock())
    with pytest.raises(SnapshotNotFound):
        store.load_snapshot("Basement", snapshot_id)


def test_no_snapshots(tmp_path):
    with pytest.raises(SnapshotNotFound, match="no snapshots"):
        ScheduleStore(tmp_path, Clock()).load_snapshot("Basement", None)


def test_snapshot_write_failure_raises(tmp_path):
    data = tmp_path / "ro"
    data.mkdir()
    data.chmod(0o500)
    try:
        with pytest.raises(OSError):
            ScheduleStore(data, Clock()).save_snapshot("Basement", {}, "v", "w")
    finally:
        data.chmod(0o700)


def test_write_count_survives_restart_and_rolls_off(tmp_path):
    clock = Clock()
    store = ScheduleStore(tmp_path, clock)
    store.append_audit({"tool": "apply", "posted": True, "result": "applied"})
    store.append_audit({"tool": "apply", "posted": False, "result": "rejected"})
    store.append_audit({"tool": "revert", "posted": True, "result": "applied"})
    clock.now += 3600
    store.append_audit({"tool": "apply", "posted": True, "result": "unknown"})
    restarted = ScheduleStore(tmp_path, clock)
    assert restarted.posted_applies_last_day() == 2
    clock.now += 24 * 3600 - 1800
    assert restarted.posted_applies_last_day() == 1
    lines = (tmp_path / "schedule-audit.jsonl").read_text().splitlines()
    assert [json.loads(line)["result"] for line in lines] == [
        "applied",
        "rejected",
        "applied",
        "unknown",
    ]


def test_sending_line_then_result_counts_once(tmp_path):
    store = ScheduleStore(tmp_path, Clock())
    store.append_audit({"tool": "apply", "phase": "sending", "posted": True, "snapshot_id": "a"})
    assert store.posted_applies_last_day() == 1
    store.append_audit({"tool": "apply", "phase": "result", "posted": True, "snapshot_id": "a"})
    assert store.posted_applies_last_day() == 1
    store.append_audit({"tool": "apply", "phase": "sending", "posted": True, "snapshot_id": "b"})
    store.append_audit({"tool": "apply", "phase": "result", "posted": False, "snapshot_id": "b"})
    assert store.posted_applies_last_day() == 1


def test_damaged_audit_line_counts_as_a_write(tmp_path):
    (tmp_path / "schedule-audit.jsonl").write_text("not json\n")
    assert ScheduleStore(tmp_path, Clock()).posted_applies_last_day() == 1


def test_kill_switch(tmp_path):
    store = ScheduleStore(tmp_path, Clock())
    assert not store.writes_disabled()
    (tmp_path / "writes-disabled").touch()
    assert store.writes_disabled()


def test_zone_slug():
    assert zone_slug("Living Room") == "living-room"
    assert zone_slug("../..") == "zone"
