import asyncio
import logging

from tests.conftest import FakeSession
from trane_watchdog.notify import Notifier

URL = "https://ntfy.example.invalid/topic"


def test_posts_plain_text():
    session = FakeSession({"/topic": [(200, None)]})
    asyncio.run(Notifier(session, URL).send("Basement schedule applied", "MON: Away"))
    assert session.calls == [("POST", URL)]
    assert session.kwargs[0]["data"] == b"MON: Away"
    assert session.kwargs[0]["headers"]["Title"] == "Basement schedule applied"


def test_failure_is_logged_not_raised(caplog):
    session = FakeSession({"/topic": [(503, None)]})
    with caplog.at_level(logging.WARNING):
        asyncio.run(Notifier(session, URL).send("t", "b"))
    assert [r.event for r in caplog.records] == ["notice_failed"]
    assert caplog.records[0].error == "HTTP 503"
    assert "topic" not in caplog.text


def test_no_url_sends_nothing():
    session = FakeSession({})
    asyncio.run(Notifier(session, None).send("t", "b"))
    assert session.calls == []
