"""JSON-lines logging to stdout, with nothing secret in it."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

MAX_ERROR_CHARS = 200

# nexia logs request payloads, including the password, at DEBUG; aiohttp and
# urllib3 can log URLs and headers; mcp and uvicorn log every request. Hold
# them at WARNING whatever else changes.
QUIET_LOGGERS = ("nexia", "aiohttp", "urllib3", "opentelemetry", "mcp", "uvicorn")

# Attributes every LogRecord has; anything else came in through `extra=`.
_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def describe(exc: BaseException) -> str:
    """`Type: message`, cut to 200 characters. Never a traceback."""
    return f"{type(exc).__name__}: {str(exc)[:MAX_ERROR_CHARS]}"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage()[: MAX_ERROR_CHARS * 2],
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and not key.startswith("_"):
                entry[key] = value
        if record.exc_info and record.exc_info[1] is not None:
            entry["error"] = describe(record.exc_info[1])
        return json.dumps(entry, default=str)


def setup(stream=None) -> None:
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
