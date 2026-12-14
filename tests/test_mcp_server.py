import json

import pytest
from starlette.testclient import TestClient

from tests.test_schedule_service import Harness
from trane_watchdog.mcp_server import APPLY_RULE, build_app

TOKEN = "k" * 40
HOST = "192.168.1.74:8787"
HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
    "authorization": f"Bearer {TOKEN}",
    "host": HOST,
}


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


@pytest.fixture
def client(h):
    with TestClient(build_app(h.service, TOKEN, [HOST]), base_url=f"http://{HOST}") as c:
        yield c


def rpc(client, method, params=None, headers=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", headers={**HEADERS, **(headers or {})}, json=body)


def call(client, name, **arguments):
    response = rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_initialize(client):
    response = rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == "trane-watchdog"
    assert "only on the user's instruction" in result["instructions"]


@pytest.mark.parametrize("auth", [None, "Bearer wrong", f"Basic {TOKEN}", f"Bearer {TOKEN}x"])
def test_wrong_token_is_401(client, h, auth):
    headers = {k: v for k, v in HEADERS.items() if k != "authorization"}
    if auth:
        headers["authorization"] = auth
    response = client.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert response.status_code == 401
    assert h.trane.posts == []


def test_foreign_host_is_421(client):
    assert rpc(client, "tools/list", headers={"host": "evil.example"}).status_code == 421


def test_exactly_four_tools_with_the_apply_rule(client):
    tools = {t["name"]: t for t in rpc(client, "tools/list").json()["result"]["tools"]}
    assert set(tools) == {"get_schedule", "preview_schedule", "apply_schedule", "revert_schedule"}
    assert APPLY_RULE in tools["apply_schedule"]["description"]
    assert APPLY_RULE in tools["revert_schedule"]["description"]
    assert "show the diff to the user" in tools["preview_schedule"]["description"].lower()
    read_only = {name for name, t in tools.items() if t["annotations"].get("readOnlyHint")}
    assert read_only == {"get_schedule", "preview_schedule"}


def test_get_preview_apply_end_to_end(client, h):
    view = call(client, "get_schedule", zone="Basement")["structuredContent"]
    assert view["writable"] is True
    groups = view["groups"]
    for period in groups[0]["periods"]:
        if period["name"] == "Away":
            period["heat"] = 63
    preview = call(
        client, "preview_schedule", zone="Basement", groups=groups, base_version=view["version"]
    )["structuredContent"]
    assert preview["result"] == "ready"
    assert h.trane.writes() == []
    applied = call(
        client,
        "apply_schedule",
        zone="Basement",
        groups=groups,
        base_version=view["version"],
        reason="Owner asked for 63 while away",
    )["structuredContent"]
    assert applied["result"] == "applied"
    assert len(h.trane.writes()) == 1
    reverted = call(client, "revert_schedule", zone="Basement")["structuredContent"]
    assert reverted["result"] == "applied"


def test_unknown_zone_is_a_tool_error(client):
    result = call(client, "get_schedule", zone="Attic")
    assert result["isError"] is True
    assert "Living Room, Bedroom, Basement" in json.dumps(result["content"])


def test_fractional_setpoint_is_refused_by_the_schema(client, h):
    view = call(client, "get_schedule", zone="Basement")["structuredContent"]
    groups = view["groups"]
    groups[0]["periods"][0]["heat"] = 70.5
    result = call(
        client,
        "apply_schedule",
        zone="Basement",
        groups=groups,
        base_version=view["version"],
        reason="r",
    )
    assert result["isError"] is True
    assert h.trane.writes() == []
