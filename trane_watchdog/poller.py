"""The poll loop: cadence, backoff, results, and the latest snapshot.

Telemetry reads this object's state from its own thread; the poller never
knows telemetry exists.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol

from .login_guard import LoginRefused
from .logs import describe
from .snapshot import Read, Snapshot, changes

MAX_DELAY_SECONDS = 1800
JITTER_SECONDS = 10
STALE_AFTER_INTERVALS = 3

_LOGGER = logging.getLogger(__name__)


class PollResult(StrEnum):
    OK = "ok"
    NOT_MODIFIED = "not_modified"
    ERROR = "error"
    AUTH = "auth"


_SUCCESS = {PollResult.OK, PollResult.NOT_MODIFIED}


class Reader(Protocol):
    async def read(self) -> Read: ...


class Poller:
    def __init__(
        self,
        reader: Reader,
        interval: int,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._reader = reader
        self._interval = interval
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter
        self._failures = 0
        self.counts = dict.fromkeys(PollResult, 0)
        self.snapshot: Snapshot | None = None
        self.fetched_at: float | None = None
        # The process start time until the first successful poll.
        self.last_success: float = clock()

    async def run(self) -> None:
        """Poll forever. Only cancellation ends it."""
        while True:
            await self.poll_once()
            await self._sleep(self.next_delay())

    async def poll_once(self) -> PollResult:
        try:
            read = await self._reader.read()
        except asyncio.CancelledError:
            raise
        except LoginRefused as exc:
            result = PollResult.AUTH
            _LOGGER.warning(
                "Poll skipped: sign-in refused",
                extra={"event": "poll_failed", "result": result, "error": describe(exc)},
            )
        except Exception as exc:
            result = PollResult.ERROR
            _LOGGER.error(
                "Poll failed",
                extra={"event": "poll_failed", "result": result, "error": describe(exc)},
            )
        else:
            result = PollResult.OK if read.modified else PollResult.NOT_MODIFIED
            self._log_changes(read.snapshot)
            now = self._clock()
            self.snapshot = read.snapshot
            self.fetched_at = now
            self.last_success = now

        self.counts[result] += 1
        self._failures = 0 if result in _SUCCESS else self._failures + 1
        return result

    def next_delay(self) -> float:
        if self._failures == 0:
            base = self._interval
        else:
            base = min(self._interval * 2 ** (self._failures - 1), MAX_DELAY_SECONDS)
        return max(0.0, base + self._jitter(-JITTER_SECONDS, JITTER_SECONDS))

    def fresh_snapshot(self) -> Snapshot | None:
        """The latest snapshot, or None when it is missing or older than three intervals."""
        if self.snapshot is None or self.fetched_at is None:
            return None
        if self._clock() - self.fetched_at > STALE_AFTER_INTERVALS * self._interval:
            return None
        return self.snapshot

    def _log_changes(self, new: Snapshot) -> None:
        for change in changes(self.snapshot, new):
            extra = {
                "event": "changed",
                "field": change.field,
                "old": change.old,
                "new": change.new,
            }
            if change.zone is not None:
                extra["zone"] = change.zone
            _LOGGER.info("Changed: %s", change.field, extra=extra)
