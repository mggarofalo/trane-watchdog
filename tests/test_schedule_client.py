import asyncio
import json

import aiohttp
import pytest

from tests.conftest import FIXTURES
from trane_watchdog.schedule import Limits, Range
from trane_watchdog.schedule_client import (
    POLL_EVERY_SECONDS,
    Declined,
    NotSent,
    OutcomeUnknown,
    ScheduleClient,
    Timeout,
    WriteDeclined,
)
from trane_watchdog.trane_client import CloudError, ScheduleEndpoints, SessionExpired

ENDPOINTS = ScheduleEndpoints(
    zone="Basement",
    read_url="https://www.tranehome.com/read",
    write_url="https://www.tranehome.com/write",
    limits=Limits(Range(55, 90), Range(60, 99), 3, 4, 10),
)
POLL = "https://www.mynexia.com/backstage/announcements/abc"
ACCEPTED = {"success": True, "result": {"polling_path": POLL}}
SAVED = {"status": "success", "options": {"message": "Schedule saved successfully."}}


def schedule_reply():
    return json.loads((FIXTURES / "schedule.json").read_text())


class FakeRequests:
    """Scripted replies: each entry is a value to return or an exception to raise."""

    def __init__(self, posts, gets):
        self.posts, self.gets = list(posts), list(gets)
        self.sent = []

    async def post_json(self, url, payload):
        self.sent.append(("POST", url, payload))
        return self._next(self.posts)

    async def get_json(self, url):
        self.sent.append(("GET", url, None))
        return self._next(self.gets)

    @staticmethod
    def _next(queue):
        if not queue:
            raise AssertionError("unexpected request")
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def client(requests, fake_time=None):
    fake_time = fake_time or FakeTime()
    return ScheduleClient(requests, sleep=fake_time.sleep, clock=fake_time.clock), fake_time


def test_read_polls_through_null_bodies():
    requests = FakeRequests([ACCEPTED], [None, None, schedule_reply()])
    sc, fake_time = client(requests)
    options = asyncio.run(sc.read(ENDPOINTS))
    assert options == schedule_reply()["options"]
    assert requests.sent[0] == ("POST", ENDPOINTS.read_url, {})
    assert [s[1] for s in requests.sent[1:]] == [POLL] * 3
    assert fake_time.sleeps == [POLL_EVERY_SECONDS] * 2


def test_read_times_out_after_45_seconds():
    requests = FakeRequests([ACCEPTED], [None] * 20)
    sc, fake_time = client(requests)
    with pytest.raises(Timeout):
        asyncio.run(sc.read(ENDPOINTS))
    assert fake_time.now == 45


def test_read_declined():
    requests = FakeRequests([ACCEPTED], [{"status": "failed"}])
    sc, _ = client(requests)
    with pytest.raises(Declined, match="failed"):
        asyncio.run(sc.read(ENDPOINTS))


def test_write_saved():
    wire = schedule_reply()["options"]
    requests = FakeRequests([ACCEPTED], [None, SAVED])
    sc, _ = client(requests)
    asyncio.run(sc.write(ENDPOINTS, wire))
    assert requests.sent[0] == ("POST", ENDPOINTS.write_url, wire)


@pytest.mark.parametrize(
    ("error", "expired"),
    [(SessionExpired("HTTP 302"), True), (CloudError(422), False)],
)
def test_write_not_sent(error, expired):
    sc, _ = client(FakeRequests([error], []))
    with pytest.raises(NotSent) as info:
        asyncio.run(sc.write(ENDPOINTS, {}))
    assert info.value.session_expired is expired


def test_write_declined_by_trane():
    sc, _ = client(FakeRequests([ACCEPTED], [{"status": "error", "options": {}}]))
    with pytest.raises(WriteDeclined):
        asyncio.run(sc.write(ENDPOINTS, {}))


def test_write_refused_in_reply():
    sc, _ = client(FakeRequests([{"success": False}], []))
    with pytest.raises(WriteDeclined):
        asyncio.run(sc.write(ENDPOINTS, {}))


@pytest.mark.parametrize(
    ("posts", "gets"),
    [
        ([aiohttp.ServerDisconnectedError()], []),
        ([TimeoutError()], []),
        ([CloudError(502)], []),
        ([ValueError("Expecting value: line 1")], []),
        ([ACCEPTED], [None] * 20),
        ([ACCEPTED], [aiohttp.ClientConnectionError()]),
        ([ACCEPTED], [{"status": "success", "options": {"message": "Something else"}}]),
        ([{"success": True}], []),
    ],
)
def test_write_outcome_unknown_is_never_retried(posts, gets):
    requests = FakeRequests(posts, gets)
    sc, _ = client(requests)
    with pytest.raises(OutcomeUnknown):
        asyncio.run(sc.write(ENDPOINTS, {}))
    assert sum(1 for method, _, _ in requests.sent if method == "POST") == 1
