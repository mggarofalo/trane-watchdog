import asyncio
import logging

import pytest

from tests.helpers import snapshot, zone
from trane_watchdog.login_guard import CredentialsRejected, LoginBudgetExhausted
from trane_watchdog.poller import Poller, PollResult
from trane_watchdog.snapshot import Read


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Script:
    """A reader that returns or raises the scripted outcomes in order."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    async def read(self):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def ok(snap=None, modified=True):
    return Read(snapshot=snap or snapshot(), modified=modified)


def poller(*outcomes, interval=120, clock=None):
    return Poller(Script(*outcomes), interval, clock=clock or Clock(), jitter=lambda a, b: 0.0)


def poll(p, times=1):
    return [asyncio.run(p.poll_once()) for _ in range(times)]


def test_results_and_counts():
    p = poller(
        ok(),
        ok(modified=False),
        RuntimeError("boom"),
        LoginBudgetExhausted("full"),
        CredentialsRejected("no"),
    )
    assert poll(p, 5) == [
        PollResult.OK,
        PollResult.NOT_MODIFIED,
        PollResult.ERROR,
        PollResult.AUTH,
        PollResult.AUTH,
    ]
    assert p.counts == {
        PollResult.OK: 1,
        PollResult.NOT_MODIFIED: 1,
        PollResult.ERROR: 1,
        PollResult.AUTH: 2,
    }


def test_success_refreshes_snapshot_and_times():
    clock = Clock()
    p = poller(ok(), RuntimeError("x"), ok(modified=False), clock=clock)
    start = p.last_success
    assert start == clock.now  # process start until the first success
    clock.now += 100
    poll(p)
    assert p.fetched_at == p.last_success == clock.now
    first = p.snapshot
    clock.now += 100
    poll(p)  # error keeps everything
    assert p.snapshot is first and p.fetched_at == clock.now - 100
    clock.now += 100
    poll(p)  # not_modified refreshes the fetch time
    assert p.fetched_at == clock.now


def test_backoff_doubles_to_cap_and_resets():
    p = poller(*[RuntimeError("x")] * 6, ok())
    delays = []
    for _ in range(6):
        poll(p)
        delays.append(p.next_delay())
    assert delays == [120, 240, 480, 960, 1800, 1800]
    poll(p)
    assert p.next_delay() == 120


def test_auth_failures_back_off_too():
    p = poller(CredentialsRejected("no"), CredentialsRejected("no"))
    poll(p, 2)
    assert p.next_delay() == 240


def test_jitter_bounds():
    p = Poller(Script(), 120, clock=Clock())
    assert all(110 <= p.next_delay() <= 130 for _ in range(200))


def test_staleness():
    clock = Clock()
    p = poller(ok(), clock=clock)
    assert p.fresh_snapshot() is None
    poll(p)
    clock.now += 360
    assert p.fresh_snapshot() is not None
    clock.now += 40  # 400 s > 3 x 120 s
    assert p.fresh_snapshot() is None


def test_never_raises_on_unexpected_errors():
    p = poller(KeyError("zones"))
    assert poll(p) == [PollResult.ERROR]


def test_cancellation_propagates():
    p = poller(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        poll(p)


def test_run_sleeps_between_polls():
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    p = Poller(
        Script(ok(), RuntimeError("x"), ok()),
        120,
        clock=Clock(),
        sleep=sleep,
        jitter=lambda a, b: 0.0,
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(p.run())
    assert sleeps == [120, 120, 120]


def test_setpoint_change_logged(caplog):
    before = snapshot(zones=[zone("Bedroom", heat_setpoint=66.0)])
    after = snapshot(zones=[zone("Bedroom", heat_setpoint=68.0)])
    p = poller(ok(before), ok(after))
    with caplog.at_level(logging.INFO, logger="trane_watchdog"):
        poll(p, 2)
    changed = [r for r in caplog.records if getattr(r, "event", None) == "changed"]
    assert len(changed) == 1
    record = changed[0]
    assert (record.zone, record.field, record.old, record.new) == (
        "Bedroom",
        "heat_setpoint",
        66.0,
        68.0,
    )


def test_failure_logged_with_short_error(caplog):
    p = poller(ValueError("x" * 5000))
    with caplog.at_level(logging.INFO, logger="trane_watchdog"):
        poll(p)
    record = next(r for r in caplog.records if getattr(r, "event", None) == "poll_failed")
    assert record.error.startswith("ValueError: ")
    assert len(record.error) == len("ValueError: ") + 200
