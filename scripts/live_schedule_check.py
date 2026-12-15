#!/usr/bin/env python3
"""Owner's live checks of schedule editing against the real Trane cloud.

FOR THE OWNER ONLY. Agents and tests never run this: it writes the real
thermostat's schedule. Run it with the watchdog deployed, agent access on and
TRANE_SCHEDULE_WRITE_ZONES=Basement. Every step pauses for you first, and
every write is reverted before the next step.

Mode `mcp` (default) runs on your Mac and talks to the watchdog like an agent:

    TRANE_MCP_TOKEN=... python3 scripts/live_schedule_check.py \\
        --url http://192.168.1.74:8787/mcp --zone Basement --results live-results.json

If a run stops partway, rerun it with --resume and the same --results file. It
skips the steps that finished, keeps the original schedule and sign-in count
from the first run, and starts again at the step that didn't finish.

Mode `raw` sends the two schedules the watchdog itself refuses (a 2 F gap and
a 07:10 start) straight to Trane, to record how Trane answers. It runs inside
the container and costs ONE recorded sign-in, through the same guard (spacing
and rejection latch) as the watchdog:

    docker compose cp scripts/live_schedule_check.py trane-watchdog:/tmp/live_check.py
    docker compose exec -e PYTHONPATH=/app trane-watchdog \\
        python3 /tmp/live_check.py raw --zone Basement

Standard library only, so it runs anywhere.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

DAYS = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
HOLD_CHECKS = 4
HOLD_CHECK_SECONDS = 60


# --- MCP mode --------------------------------------------------------------


class Watchdog:
    """A minimal MCP client for the watchdog's stateless JSON endpoint."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url
        self.token = token
        self.calls = 0

    def call(self, tool: str, **arguments):
        self.calls += 1
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": self.calls,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310 - the owner's own LAN URL
            self.url,
            data=body,
            headers={
                "authorization": f"Bearer {self.token}",
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
                "mcp-protocol-version": "2025-06-18",
            },
        )
        with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310
            result = json.loads(response.read())["result"]
        if result.get("isError"):
            raise RuntimeError(json.dumps(result.get("content"))[:500])
        return result["structuredContent"]


class Run:
    def __init__(self, args) -> None:
        token = os.environ.get("TRANE_MCP_TOKEN", "")
        if len(token) < 32:
            sys.exit("Set TRANE_MCP_TOKEN in the environment first.")
        self.w = Watchdog(args.url, token)
        self.zone = args.zone
        self.results_path = args.results
        self.results: dict = {"zone": self.zone, "started": _now(), "steps": {}}
        if args.resume:
            with open(self.results_path, encoding="utf-8") as handle:
                self.results = json.load(handle)
            if self.results.get("zone") != self.zone:
                sys.exit(f"{self.results_path} is for zone {self.results.get('zone')}")
        self.only = set(args.only or [])

    # helpers

    def save(self) -> None:
        with open(self.results_path, "w", encoding="utf-8") as handle:
            json.dump(self.results, handle, indent=2)

    def record(self, step: str, **facts) -> None:
        self.results["steps"].setdefault(step, {}).update(facts)
        self.save()

    def get(self):
        return self.w.call("get_schedule", zone=self.zone)

    def week(self, view) -> dict[str, list[dict]]:
        """Day name to periods, from a view's groups."""
        days = {}
        for group in view["groups"]:
            for day in group["days"]:
                days[day] = copy.deepcopy(group["periods"])
        return days

    @staticmethod
    def groups(week: dict[str, list[dict]]) -> list[dict]:
        return [{"days": [day], "periods": week[day]} for day in DAYS]

    def apply(self, step: str, view, week, reason: str):
        """Preview, then apply, against `view`: the read the step's change starts from."""
        preview = self.w.call(
            "preview_schedule",
            zone=self.zone,
            groups=self.groups(week),
            base_version=view["version"],
        )
        print(f"\nPreview: {preview['result']} - {preview['detail']}")
        for line in preview["diff"]:
            print(f"  {line}")
        for line in preview["errors"] + preview["warnings"]:
            print(f"  ! {line}")
        self.record(step, preview=preview)
        if preview["result"] != "ready" or not confirm("Apply this?"):
            return None
        started = time.monotonic()
        outcome = self.w.call(
            "apply_schedule",
            zone=self.zone,
            groups=self.groups(week),
            base_version=view["version"],
            reason=reason,
        )
        self.record(step, apply=outcome, apply_seconds=round(time.monotonic() - started, 1))
        print(f"Apply: {outcome['result']} - {outcome['detail']}")
        return outcome

    def revert(self, step: str) -> None:
        outcome = self.w.call("revert_schedule", zone=self.zone)
        self.record(step, revert=outcome)
        print(f"Revert: {outcome['result']} - {outcome['detail']}")
        if outcome["result"] != "applied":
            print("!! The revert did not apply. Fix the schedule in the app before going on.")
            confirm("Continue anyway?") or sys.exit(1)

    def ask_seconds(self, step: str, what: str) -> None:
        started = time.monotonic()
        answer = input(f"{what} Press Enter when you see it, or type 'no': ").strip()
        self.record(
            step,
            seen=answer.lower() != "no",
            seen_after_seconds=round(time.monotonic() - started, 1),
            note=answer,
        )

    def wants(self, step: str) -> bool:
        return not self.only or step in self.only

    def done(self, step: str) -> bool:
        return bool(self.results["steps"].get(step, {}).get("done"))

    # steps

    def run(self) -> None:
        print(__doc__.split("Mode `raw`")[0])
        original = self.results["steps"].get("0-start", {}).get("original")
        if original:
            print(f"Resuming {self.results_path}; original version {original['version'][:19]}…")
        else:
            logins = input("Before starting: trane_logins_total{result='ok'} in Grafana (number): ")
            self.record("0-start", logins_ok_before=logins.strip())
            original = self.get()
            self.record("0-start", original=original)
            print(f"{self.zone}: version {original['version'][:19]}…, hold {original['hold']}")
        if not original["writable"]:
            sys.exit(f"{self.zone} is not writable: {original['unwritable_reason']}")
        steps = [
            ("1-future-period", self.step_future_period),
            ("2-current-period", self.step_current_period),
            ("3-saturday-only", self.step_saturday_only),
            ("4-during-hold", self.step_during_hold),
            ("6-three-periods", self.step_three_periods),
            ("7-conflict", self.step_conflict),
            ("8-kill-switch", self.step_kill_switch),
            ("10-offline", self.step_offline),
        ]
        for name, step in steps:
            if self.done(name):
                print(f"=== Step {name}: done in an earlier run, skipped.")
            elif (
                self.wants(name)
                and confirm(f"\n=== Step {name}: run it?")
                and step(name) is not False  # False: stopped before the step's check
            ):
                self.record(name, done=True)
        self.step_finish("9-notices-and-sign-ins", original)

    def step_future_period(self, step: str) -> None:
        view = self.get()
        week = self.week(view)
        today, index = _today(), _next_period(week[_today()])
        period = week[today][index]
        period["heat"] += 1
        print(f"Raising {today} {period['name']} ({period['start']}) heat to {period['heat']}.")
        if self.apply(step, view, week, f"live check {step}"):
            self.ask_seconds(step, "Check the iOS app and the thermostat's schedule.")
            self.revert(step)

    def step_current_period(self, step: str) -> None:
        view = self.get()
        week = self.week(view)
        today = _today()
        period = week[today][_current_period(week[today])]
        period["heat"] += 1
        print(f"Raising the active period {today} {period['name']} heat to {period['heat']}.")
        if self.apply(step, view, week, f"live check {step}"):
            self.ask_seconds(step, "Watch the thermostat's active heat setpoint (and Grafana).")
            self.revert(step)

    def step_saturday_only(self, step: str) -> None:
        view = self.get()
        before = self.week(view)
        week = copy.deepcopy(before)
        week["SAT"][-1]["heat"] += 1
        if self.apply(step, view, week, f"live check {step}"):
            after = self.week(self.get())
            others_same = all(after[d] == before[d] for d in DAYS if d != "SAT")
            self.record(step, other_days_unchanged=others_same, saturday=after["SAT"])
            print(f"Other days unchanged: {others_same}")
            self.revert(step)

    def step_during_hold(self, step: str) -> bool | None:
        input("Set a temperature hold on this zone at the thermostat or in the app, then Enter: ")
        # The watchdog learns of a hold from its 2-minute poll, and every get_schedule is a
        # cloud read counted against the 30-an-hour cap: check once a minute, at most 4 times.
        print("Waiting up to 4 minutes for the watchdog to see the hold…")
        for attempt in range(HOLD_CHECKS):
            if attempt:
                time.sleep(HOLD_CHECK_SECONDS)
            view = self.get()
            print(f"  watchdog reports hold: {view['hold']}")
            if view["hold"] == "hold":
                break
        self.record(step, hold_seen=view["hold"])
        if view["hold"] != "hold" and not confirm("The watchdog doesn't see a hold. Go on anyway?"):
            return False
        week = self.week(view)
        week[_today()][_next_period(week[_today()])]["heat"] += 1
        if self.apply(step, view, week, f"live check {step}"):
            kept = confirm("Is the hold still in place on the thermostat?")
            saved = confirm("Does the app show the changed schedule?")
            self.record(step, hold_kept=kept, schedule_saved=saved)
            self.revert(step)
        input("End the hold (resume the schedule) yourself, then Enter: ")

    def step_three_periods(self, step: str) -> None:
        view = self.get()
        week = self.week(view)
        day = _today()
        if len(week[day]) < 4:
            print("Today doesn't have 4 periods; skipping.")
            return
        del week[day][2]
        print(f"Removing the third period on {day}.")
        if self.apply(step, view, week, f"live check {step}"):
            self.record(step, read_back=self.week(self.get())[day])
            self.revert(step)

    def step_conflict(self, step: str) -> None:
        view = self.get()
        week = self.week(view)
        week[_today()][_next_period(week[_today()])]["heat"] += 1
        input("Now change any period of this zone in the iOS app, save, then Enter: ")
        outcome = self.w.call(
            "apply_schedule",
            zone=self.zone,
            groups=self.groups(week),
            base_version=view["version"],
            reason=f"live check {step}",
        )
        self.record(step, apply=outcome)
        print(f"Apply with the old version: {outcome['result']} (expected conflict)")
        input("Undo your app edit by hand, then Enter: ")

    def step_kill_switch(self, step: str) -> None:
        input("On the homelab: touch data/writes-disabled, then Enter: ")
        view = self.get()
        outcome = self.w.call(
            "apply_schedule",
            zone=self.zone,
            groups=view["groups"],
            base_version=view["version"],
            reason=f"live check {step}",
        )
        self.record(step, apply=outcome)
        print(f"Apply with the kill switch on: {outcome['result']} (expected refused)")
        input("Now remove data/writes-disabled, then Enter: ")

    def step_offline(self, step: str) -> None:
        input(
            "Turn the thermostat off at its breaker, wait for trane_system_state offline, Enter: "
        )
        view = self.get()
        week = self.week(view)
        week[_today()][_next_period(week[_today()])]["heat"] += 1
        outcome = self.w.call(
            "apply_schedule",
            zone=self.zone,
            groups=self.groups(week),
            base_version=view["version"],
            reason=f"live check {step}",
        )
        self.record(step, apply=outcome)
        print(f"Apply while offline: {outcome['result']} (expected refused)")
        if outcome["result"] == "applied":
            print("!! The thermostat was online and the write landed. Reverting it.")
            self.revert(step)
        input("Turn the thermostat back on, then Enter: ")

    def step_finish(self, step: str, original) -> None:
        final = self.get()
        restored = final["version"] == original["version"]
        print(f"\nSchedule restored to the original: {restored}")
        notices = confirm("Did an ntfy notice arrive for every apply and revert?")
        logins = input("trane_logins_total{result='ok'} now (number): ").strip()
        self.record(step, restored=restored, notices_arrived=notices, logins_ok_after=logins)
        self.results["finished"] = _now()
        self.save()
        print(f"Results: {self.results_path}")
        if not restored:
            print("!! The schedule differs from the original. Restore it in the app.")


# --- raw mode (inside the container, one sign-in) ---------------------------


async def raw(zone: str) -> None:
    import aiohttp

    from trane_watchdog.config import load
    from trane_watchdog.login_guard import LoginGuard
    from trane_watchdog.schedule_client import ScheduleClient
    from trane_watchdog.trane_client import GuardedNexiaHome, TraneClient

    print("This signs in to Trane Home ONCE (recorded in the ledger) and writes the schedule.")
    if not confirm("Go ahead?"):
        return
    config = load(os.environ)
    guard = LoginGuard(config.ledger_path, config.salt_path, config.username, config.password)
    results = {"zone": zone, "started": _now(), "cases": {}}
    async with aiohttp.ClientSession() as session:
        client = TraneClient(GuardedNexiaHome(session, config, guard), guard)
        await client.read()
        async with client.cloud() as cloud:
            endpoints = cloud.schedules()[zone]
            schedules = ScheduleClient(cloud)
            original = await schedules.read(endpoints)
            results["original"] = original
            cases = {
                "gap-2F": lambda w: w["days"][0]["periods"][0]["value"].update(
                    cool=w["days"][0]["periods"][0]["value"]["heat"] + 2
                ),
                "start-07:10": lambda w: w["days"][0]["periods"][1].update(time=430),
            }
            for name, change in cases.items():
                if not confirm(f"Send case {name} (SUN only)?"):
                    continue
                wire = copy.deepcopy(original)
                change(wire)
                try:
                    await schedules.write(endpoints, wire)
                    outcome = "saved"
                except Exception as exc:  # noqa: BLE001 - recording Trane's answer is the point
                    outcome = f"{type(exc).__name__}: {exc}"
                after = await schedules.read(endpoints)
                results["cases"][name] = {"outcome": outcome, "read_back": after}
                print(f"{name}: {outcome}")
                if after != original:
                    await schedules.write(endpoints, original)
                    restored = await schedules.read(endpoints) == original
                    results["cases"][name]["restored"] = restored
                    print(f"  restored: {restored}")
    json.dump(results, sys.stdout, indent=2)
    print()


# --- shared -----------------------------------------------------------------


def confirm(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _today() -> str:
    # Python's Monday is 0; Trane's week starts on Sunday.
    return DAYS[(datetime.datetime.now().weekday() + 1) % 7]  # noqa: DTZ005 - the house's local time


def _minutes(start: str) -> int:
    hours, minutes = start.split(":")
    return int(hours) * 60 + int(minutes)


def _current_period(periods: list[dict]) -> int:
    now = datetime.datetime.now()  # noqa: DTZ005 - the house's local time
    minutes = now.hour * 60 + now.minute
    started = [i for i, p in enumerate(periods) if _minutes(p["start"]) <= minutes]
    return started[-1] if started else len(periods) - 1


def _next_period(periods: list[dict]) -> int:
    return (_current_period(periods) + 1) % len(periods)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("mode", nargs="?", choices=["mcp", "raw"], default="mcp")
    parser.add_argument("--url", default="http://192.168.1.74:8787/mcp")
    parser.add_argument("--zone", default="Basement")
    parser.add_argument("--results", default="live-schedule-results.json")
    parser.add_argument("--only", action="append", help="Run only this step (repeatable)")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue the run in --results: skip finished steps and keep the original",
    )
    args = parser.parse_args()
    if args.mode == "raw":
        asyncio.run(raw(args.zone))
    else:
        Run(args).run()


if __name__ == "__main__":
    main()
