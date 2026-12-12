"""The owner's live-check script is never run by tests; only its pure helpers are checked."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "live_schedule_check.py"


def load():
    spec = importlib.util.spec_from_file_location("live_schedule_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_period_helpers():
    script = load()
    periods = [{"start": "06:00"}, {"start": "08:00"}, {"start": "18:00"}, {"start": "22:00"}]
    assert script._minutes("18:30") == 1110
    assert script._next_period(periods) == (script._current_period(periods) + 1) % 4


def test_groups_list_every_day_once():
    script = load()
    week = {day: [{"name": "Home"}] for day in script.DAYS}
    groups = script.Run.groups(week)
    assert [g["days"] for g in groups] == [[day] for day in script.DAYS]
