"""Sign-in protection: a persisted ledger, attempt spacing, and the rejection latch.

Successful and failed sign-ins are different. Lockout comes from failed ones,
so credentials Trane rejected are never tried again, across restarts: the
ledger keeps a salted fingerprint of them. Successful sign-ins are not capped;
they are only spaced at least SPACING_SECONDS apart, so a restart loop can't
hammer the account.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any

SPACING_SECONDS = 300
KEEP_SECONDS = 24 * 60 * 60
SALT_BYTES = 32

_LOGGER = logging.getLogger(__name__)


class SignInResult(StrEnum):
    OK = "ok"
    REJECTED = "rejected"
    # No verdict: HTTP 5xx, a timeout, a connection error.
    ERROR = "error"


PENDING = "pending"
_ENTRY_RESULTS = {PENDING, *SignInResult}


class LoginRefused(Exception):
    """The guard did not allow a sign-in. No request was sent."""


class LoginTooSoon(LoginRefused):
    pass


class CredentialsRejected(LoginRefused):
    pass


class LoginGuard:
    def __init__(
        self,
        ledger_path: Path,
        salt_path: Path,
        username: str,
        password: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._ledger_path = ledger_path
        self._salt_path = salt_path
        self._credentials = f"{username}\0{password}".encode()
        self._clock = clock
        self._fingerprint: str | None = None
        # Telemetry reads the ledger from the exporter thread.
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """Record a pending sign-in attempt, or raise LoginRefused.

        An OSError from the salt or the ledger propagates: an attempt that can't
        be recorded must not be made.
        """
        with self._lock:
            state = self._load()
            if state["rejected"] == self._fingerprint_of_credentials():
                raise CredentialsRejected(
                    "Trane rejected these credentials; change them and restart"
                )
            now = self._clock()
            last = max((entry["t"] for entry in state["attempts"]), default=None)
            if last is not None and now - last < SPACING_SECONDS:
                raise LoginTooSoon(
                    f"last sign-in attempt {int(now - last)} s ago; "
                    f"waiting until {SPACING_SECONDS} s have passed"
                )
            state["attempts"].append({"t": now, "result": PENDING})
            self._save(state)

    def record(self, result: SignInResult) -> None:
        """Record the outcome of the attempt acquire() allowed."""
        with self._lock:
            state = self._load()
            for entry in reversed(state["attempts"]):
                if entry["result"] == PENDING:
                    entry["result"] = result.value
                    break
            state["totals"][result.value] += 1
            if result is SignInResult.REJECTED:
                state["rejected"] = self._fingerprint_of_credentials()
            elif result is SignInResult.OK:
                state["rejected"] = None
            self._save(state)

    def blocked(self) -> bool:
        """True while the current credentials are latched as rejected."""
        with self._lock:
            return self._load()["rejected"] == self._fingerprint_of_credentials()

    def totals(self) -> dict[str, int]:
        """Sign-ins by result since the ledger was created; never reset by a restart."""
        with self._lock:
            return dict(self._load()["totals"])

    # Ledger file

    def _load(self) -> dict[str, Any]:
        now = self._clock()
        try:
            state = _parse(json.loads(self._ledger_path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return _empty()
        except (OSError, ValueError) as exc:
            # Self-healing: start over, but make the next sign-in wait out the spacing.
            _LOGGER.error(
                "Sign-in ledger unreadable; reset it and waiting before the next sign-in",
                extra={"event": "ledger_reset", "error": type(exc).__name__},
            )
            state = _empty()
            state["attempts"].append({"t": now, "result": PENDING})
            self._save(state)
            return state
        state["attempts"] = [e for e in state["attempts"] if now - e["t"] < KEEP_SECONDS]
        return state

    def _save(self, state: dict[str, Any]) -> None:
        _write_durably(self._ledger_path, json.dumps(state).encode())

    # Fingerprint

    def _fingerprint_of_credentials(self) -> str:
        if self._fingerprint is None:
            salt = self._salt()
            self._fingerprint = hmac.new(salt, self._credentials, hashlib.sha256).hexdigest()
        return self._fingerprint

    def _salt(self) -> bytes:
        self._salt_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self._salt_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            try:
                os.write(fd, os.urandom(SALT_BYTES))
                os.fsync(fd)
            finally:
                os.close(fd)
            _fsync_dir(self._salt_path.parent)
        salt = self._salt_path.read_bytes()
        if len(salt) != SALT_BYTES:
            # Regenerating it would forget which credentials were rejected.
            raise OSError(f"{self._salt_path.name} is damaged; delete it to start over")
        return salt


def _empty() -> dict[str, Any]:
    return {"attempts": [], "rejected": None, "totals": {r.value: 0 for r in SignInResult}}


def _parse(raw: object) -> dict[str, Any]:
    """Validate the ledger's shape, or raise ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("ledger is not an object")
    attempts, rejected, totals = raw.get("attempts"), raw.get("rejected"), raw.get("totals")
    if not isinstance(attempts, list) or not all(
        isinstance(e, dict) and _is_number(e.get("t")) and e.get("result") in _ENTRY_RESULTS
        for e in attempts
    ):
        raise ValueError("ledger attempts are malformed")
    if rejected is not None and not isinstance(rejected, str):
        raise ValueError("ledger latch is malformed")
    if not isinstance(totals, dict) or not all(
        isinstance(totals.get(r.value), int) and not isinstance(totals.get(r.value), bool)
        for r in SignInResult
    ):
        raise ValueError("ledger totals are malformed")
    return {
        "attempts": [{"t": float(e["t"]), "result": e["result"]} for e in attempts],
        "rejected": rejected,
        "totals": {r.value: totals[r.value] for r in SignInResult},
    }


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _write_durably(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
