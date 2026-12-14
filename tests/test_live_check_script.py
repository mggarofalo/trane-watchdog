"""The owner's live-check script is never run by tests; only its pure helpers are checked."""

import importlib.util
from pathlib import Path

import pytest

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


def test_resume_skips_finished_steps_and_keeps_the_original(tmp_path, monkeypatch):
    script = load()
    results = tmp_path / "results.json"
    original = {"version": "sha256:" + "0" * 64}
    results.write_text(
        '{"zone": "Basement", "started": "x", "steps": {'
        '"0-start": {"original": {"version": "sha256:' + "0" * 64 + '"}},'
        '"1-future-period": {"done": true}, "4-during-hold": {}}}'
    )
    monkeypatch.setenv("TRANE_MCP_TOKEN", "t" * 32)
    args = script.argparse.Namespace(
        url="http://x/mcp", zone="Basement", results=str(results), only=None, resume=True
    )
    run = script.Run(args)
    assert run.results["steps"]["0-start"]["original"] == original
    assert run.done("1-future-period")
    assert not run.done("4-during-hold")


def test_resume_refuses_another_zones_results(tmp_path, monkeypatch):
    script = load()
    results = tmp_path / "results.json"
    results.write_text('{"zone": "Bedroom", "started": "x", "steps": {}}')
    monkeypatch.setenv("TRANE_MCP_TOKEN", "t" * 32)
    args = script.argparse.Namespace(
        url="http://x/mcp", zone="Basement", results=str(results), only=None, resume=True
    )
    with pytest.raises(SystemExit, match="Bedroom"):
        script.Run(args)
