import io
import json
import logging

import pytest

from trane_watchdog import logs


@pytest.fixture
def stream():
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    buffer = io.StringIO()
    logs.setup(buffer)
    yield buffer
    root.handlers[:], level = saved
    root.setLevel(level)
    for name in logs.QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)


def lines(buffer):
    return [json.loads(line) for line in buffer.getvalue().splitlines()]


def test_json_line_with_extras(stream):
    logging.getLogger("trane_watchdog.x").info("Changed: %s", "mode", extra={"zone": "Bedroom"})
    [entry] = lines(stream)
    assert entry["level"] == "INFO"
    assert entry["logger"] == "trane_watchdog.x"
    assert entry["msg"] == "Changed: mode"
    assert entry["zone"] == "Bedroom"
    assert entry["ts"].endswith("+00:00")


def test_exceptions_are_short_and_without_traceback(stream):
    try:
        raise ValueError("body " * 2000)
    except ValueError:
        logging.getLogger("trane_watchdog").exception("Poll failed")
    [entry] = lines(stream)
    assert entry["error"].startswith("ValueError: body")
    assert len(entry["error"]) <= len("ValueError: ") + 200
    assert "Traceback" not in stream.getvalue()


def test_library_debug_payloads_suppressed(stream):
    logging.getLogger("nexia.home").debug("POST payload {'password': 'hunter2'}")
    logging.getLogger("aiohttp.client").info("request headers")
    assert stream.getvalue() == ""


def test_describe():
    assert logs.describe(KeyError("zones")) == "KeyError: 'zones'"


def test_mcp_and_uvicorn_are_quiet(stream):
    logging.getLogger("mcp.server.streamable_http_manager").info("session started")
    logging.getLogger("uvicorn.error").info("Started server process")
    assert stream.getvalue() == ""
