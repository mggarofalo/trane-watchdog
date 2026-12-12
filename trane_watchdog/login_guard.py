"""The sign-in budget: a persisted ledger of attempts, and the rejection latch.

Every start is a password sign-in, and repeated sign-ins can lock the owner's
Trane Home account. So every attempt is written to disk (and fsynced) before
it is made, and no more than LIMIT attempts are allowed in any WINDOW,
whatever restarts happen in between.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

LIMIT = 6
WINDOW_SECONDS = 24 * 60 * 60

_LOGGER = logging.getLogger(__name__)


class LoginRefused(Exception):
    """The guard did not allow a sign-in. No request was sent."""


class LoginBudgetExhausted(LoginRefused):
    pass


class CredentialsRejected(LoginRefused):
    pass


class LoginGuard:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        # Telemetry reads the ledger from the exporter thread.
        self._lock = threading.Lock()
        self._rejected = False

    def acquire(self) -> None:
        """Record a sign-in attempt, or raise LoginRefused.

        An OSError from writing the ledger propagates: an attempt that can't be
        recorded must not be made.
        """
        if self._rejected:
            raise CredentialsRejected("Trane rejected the credentials; restart after fixing them")
        with self._lock:
            attempts = self._recent()
            if len(attempts) >= LIMIT:
                raise LoginBudgetExhausted(
                    f"{len(attempts)} sign-ins in the last 24 hours; refusing another"
                )
            attempts.append(self._clock())
            self._write(attempts)

    def reject(self) -> None:
        """Latch: refuse every sign-in until the process restarts."""
        self._rejected = True

    @property
    def rejected(self) -> bool:
        return self._rejected

    def blocked(self) -> bool:
        """True when the next sign-in would be refused."""
        return self._rejected or self.attempts_last_24h() >= LIMIT

    def attempts_last_24h(self) -> int:
        with self._lock:
            return len(self._recent())

    def _recent(self) -> list[float]:
        now = self._clock()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(raw, list) or not all(
                isinstance(t, int | float) and not isinstance(t, bool) for t in raw
            ):
                raise ValueError("ledger is not a list of timestamps")
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            # Fail safe and self-healing: treat the budget as spent for one window.
            _LOGGER.error(
                "Sign-in ledger unreadable; blocking sign-in for 24 hours",
                extra={"event": "ledger_reset", "error": type(exc).__name__},
            )
            raw = [now] * LIMIT
            self._write(raw)
        return [float(t) for t in raw if now - t < WINDOW_SECONDS]

    def _write(self, attempts: list[float]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(attempts, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self._path)
        directory = os.open(self._path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
