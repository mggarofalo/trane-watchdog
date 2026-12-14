"""Shared test helpers. No test may open a network connection."""

from __future__ import annotations

import copy
import json
import socket
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any test that tries to reach Trane, the collector or anything else."""

    def refuse(*args, **kwargs):
        raise AssertionError("tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def house_doc() -> dict[str, Any]:
    """A fresh copy of the scrubbed three-zone house document."""
    return json.loads((FIXTURES / "house.json").read_text())


def thermostat_of(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["result"]["_links"]["child"][0]["data"]["items"][0]


def feature(items: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(item for item in items if item.get("name") == name)


SIGN_IN_OK = {"success": True, "result": {"mobile_id": 1, "api_key": "test-key"}}
SESSION_OK = {"result": {"_links": {"child": [{"data": {"id": 1, "name": "Home"}}]}}}


class FakeResponse:
    def __init__(
        self, method: str, url: str, status: int, body: Any = None, etag: str | None = None
    ):
        self.method = method
        self.url = URL(url)
        self.status = status
        self._body = body
        self.headers = {"etag": etag} if etag else {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, loads=None, **kwargs):
        return copy.deepcopy(self._body)

    async def text(self):
        return json.dumps(self._body)

    async def release(self):
        return None

    def raise_for_status(self):
        if self.status >= 400:
            info = aiohttp.RequestInfo(
                url=self.url,
                method=self.method,
                headers=CIMultiDictProxy(CIMultiDict()),
                real_url=self.url,
            )
            raise aiohttp.ClientResponseError(info, (), status=self.status, message="fake")


class FakeSession:
    """Stands in for aiohttp.ClientSession; answers from scripted queues.

    `routes` maps a URL suffix (e.g. "/accounts/sign_in") to a list of
    (status, body) or (status, body, etag) tuples, consumed in order.
    """

    def __init__(self, routes: dict[str, list[tuple]]):
        self.routes = {key: list(value) for key, value in routes.items()}
        self.calls: list[tuple[str, str]] = []
        self.kwargs: list[dict[str, Any]] = []

    def _answer(self, method: str, url, kwargs=None) -> FakeResponse:
        url = str(url)
        self.calls.append((method, url))
        self.kwargs.append(kwargs or {})
        for suffix, queue in self.routes.items():
            if url.endswith(suffix):
                if not queue:
                    raise AssertionError(f"unexpected extra {method} {url}")
                return FakeResponse(method, url, *queue.pop(0))
        raise AssertionError(f"unexpected {method} {url}")

    async def get(self, url, **kwargs):
        return self._answer("GET", url, kwargs)

    async def post(self, url, **kwargs):
        return self._answer("POST", url, kwargs)

    async def put(self, url, **kwargs):
        raise AssertionError("the watchdog must never PUT")

    def count(self, suffix: str) -> int:
        return sum(1 for _, url in self.calls if url.endswith(suffix))
