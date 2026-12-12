"""Schedule requests on the shared session: trusted hosts, no redirects, no sign-in."""

import asyncio

import pytest

from tests.conftest import SESSION_OK, SIGN_IN_OK, FakeSession, house_doc
from tests.test_trane_client import HOUSE, SESSION, SIGN_IN, Clock, config, make_guard
from trane_watchdog.login_guard import CredentialsRejected
from trane_watchdog.schedule import Limits, Range
from trane_watchdog.trane_client import (
    CloudError,
    GuardedNexiaHome,
    NotSignedIn,
    SessionExpired,
    TraneClient,
    UntrustedUrl,
)

READ = (
    "https://www.tranehome.com/mobile/thermostat_schedules/get_active_schedule"
    "?device_identifier=0000000001-3"
)
POLL = "https://www.mynexia.com/backstage/announcements/abc123"
SIGNED_IN = {
    SIGN_IN: [(200, SIGN_IN_OK)],
    SESSION: [(200, SESSION_OK)],
    HOUSE: [(200, house_doc())],
}


class Lazy:
    """A TraneClient built on first use, inside the running event loop (nexia needs one)."""

    def __init__(self, session, guard, tmp_path):
        self._args = (session, guard, tmp_path)
        self._client = None

    def __getattr__(self, name):
        if self._client is None:
            session, guard, tmp_path = self._args
            home = GuardedNexiaHome(session, config(tmp_path), guard)
            self._client = TraneClient(home, guard)
        return getattr(self._client, name)


def client_for(tmp_path, routes):
    session = FakeSession(routes)
    guard = make_guard(tmp_path, Clock())
    return Lazy(session, guard, tmp_path), session, guard


def signed_in(tmp_path, extra=None):
    """A client that signs in on its first read, plus its session and guard."""
    return client_for(tmp_path, {**SIGNED_IN, **(extra or {})})


def run(client, job):
    async def go():
        await client.read()
        async with client.cloud() as cloud:
            return await job(cloud)

    return asyncio.run(go())


def test_schedules_come_from_the_zone_json(tmp_path):
    client, _, _ = signed_in(tmp_path)

    async def job(cloud):
        return cloud.schedules()

    schedules = run(client, job)
    assert list(schedules) == ["Living Room", "Bedroom", "Basement"]
    basement = schedules["Basement"]
    assert basement.read_url == READ
    assert basement.write_url.endswith("/set_active_schedule?device_identifier=0000000001-3")
    assert basement.limits == Limits(Range(55, 90), Range(60, 99), 3, 4, 10)


def test_post_sends_no_redirects_and_the_api_key(tmp_path):
    client, session, _ = signed_in(tmp_path, {"device_identifier=0000000001-3": [(200, {"ok": 1})]})

    async def job(cloud):
        return await cloud.post_json(READ, {})

    assert run(client, job) == {"ok": 1}
    sent = session.kwargs[-1]
    assert sent["allow_redirects"] is False
    assert sent["headers"]["X-ApiKey"] == "test-key"
    assert sent["json"] == {}


def test_null_body_is_none(tmp_path):
    client, _, _ = signed_in(tmp_path, {"/announcements/abc123": [(200, None)]})

    async def job(cloud):
        return await cloud.get_json(POLL)

    assert run(client, job) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.invalid/backstage/announcements/abc",
        "http://www.mynexia.com/backstage/announcements/abc",
        "https://www.mynexia.com:8443/backstage/announcements/abc",
        "https://www.mynexia.com.evil.invalid/x",
    ],
)
def test_untrusted_url_is_never_requested(tmp_path, url):
    client, session, _ = signed_in(tmp_path)

    async def job(cloud):
        before = len(session.calls)
        with pytest.raises(UntrustedUrl) as info:
            await cloud.get_json(url)
        assert "announcements" not in str(info.value)
        return len(session.calls) - before

    assert run(client, job) == 0


def test_redirect_is_session_expired_and_never_signs_in(tmp_path):
    client, session, guard = signed_in(tmp_path, {"device_identifier=0000000001-3": [(302, None)]})

    async def job(cloud):
        with pytest.raises(SessionExpired):
            await cloud.post_json(READ, {})

    run(client, job)
    assert session.count(SIGN_IN) == 1
    assert guard.totals() == {"ok": 1, "rejected": 0, "error": 0}


def test_http_error_is_cloud_error(tmp_path):
    client, _, _ = signed_in(tmp_path, {"device_identifier=0000000001-3": [(500, None)]})

    async def job(cloud):
        with pytest.raises(CloudError):
            await cloud.post_json(READ, {})

    run(client, job)


def test_not_signed_in_sends_nothing(tmp_path):
    client, session, guard = client_for(tmp_path, {})

    async def go():
        async with client.cloud():
            pass

    with pytest.raises(NotSignedIn):
        asyncio.run(go())
    assert session.calls == []
    assert guard.totals() == {"ok": 0, "rejected": 0, "error": 0}


def test_latched_guard_sends_nothing(tmp_path):
    client, session, guard = client_for(tmp_path, {SIGN_IN: [(401, None)]})

    async def go():
        with pytest.raises(CredentialsRejected):
            await client.read()
        with pytest.raises(CredentialsRejected):
            async with client.cloud():
                pass

    asyncio.run(go())
    assert session.calls == [("POST", session.calls[0][1])]


def test_poll_waits_while_a_schedule_job_holds_the_lock(tmp_path):
    client, session, _ = signed_in(tmp_path)
    session.routes[HOUSE] = [(200, house_doc()), (304, None)]

    async def go():
        await client.read()
        release = asyncio.Event()
        order = []

        async def job():
            async with client.cloud():
                order.append("job start")
                await release.wait()
                order.append("job end")

        async def poll():
            await client.read()
            order.append("poll")

        job_task = asyncio.create_task(job())
        await asyncio.sleep(0)
        poll_task = asyncio.create_task(poll())
        for _ in range(5):
            await asyncio.sleep(0)
        assert order == ["job start"]
        release.set()
        await asyncio.gather(job_task, poll_task)
        return order

    assert asyncio.run(go()) == ["job start", "job end", "poll"]
