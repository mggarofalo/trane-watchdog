"""Read and write a zone schedule: POST, then poll the returned path.

Trane answers a schedule request with a `polling_path`; GETting it returns
`null` until the job is done, then `{"status": "success", "options": …}`.
Nothing here retries a write.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from .trane_client import CloudError, ScheduleEndpoints, SessionExpired, UntrustedUrl

POLL_EVERY_SECONDS = 3
POLL_FOR_SECONDS = 45
SAVED = "Schedule saved successfully."


class Requests(Protocol):
    async def post_json(self, url: str, payload: dict[str, Any]) -> Any: ...
    async def get_json(self, url: str) -> Any: ...


class ScheduleJobError(Exception):
    """A schedule job didn't finish with success. The message never holds a URL."""


class Timeout(ScheduleJobError):
    pass


class Declined(ScheduleJobError):
    """Trane finished the job with something other than success."""


class UnexpectedReply(ScheduleJobError):
    pass


# Write outcomes the service maps to results.


class NotSent(Exception):
    """The write POST was refused before Trane took it: nothing was written."""

    def __init__(self, message: str, *, session_expired: bool) -> None:
        super().__init__(message)
        self.session_expired = session_expired


class WriteDeclined(Exception):
    """Trane took the write and said no."""


class OutcomeUnknown(Exception):
    """The write may or may not have been saved."""


class ScheduleClient:
    def __init__(
        self,
        requests: Requests,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._requests = requests
        self._sleep = sleep
        self._clock = clock

    async def read(self, endpoints: ScheduleEndpoints) -> Any:
        """The zone's wire options. Raises SessionExpired, UntrustedUrl, CloudError,
        ScheduleJobError or I/O errors."""
        return await self._job(endpoints.read_url, {})

    async def write(self, endpoints: ScheduleEndpoints, wire: dict[str, Any]) -> None:
        """Post a wire schedule once. Raises NotSent, WriteDeclined or OutcomeUnknown."""
        try:
            reply = await self._requests.post_json(endpoints.write_url, wire)
        except SessionExpired as exc:
            raise NotSent(str(exc), session_expired=True) from None
        except UntrustedUrl as exc:
            # Checked before anything is sent.
            raise NotSent(str(exc), session_expired=False) from None
        except CloudError as exc:
            if exc.status >= 500:
                # A gateway error can come after Trane queued the job.
                raise OutcomeUnknown(str(exc)) from None
            raise NotSent(str(exc), session_expired=False) from None
        except Exception as exc:  # noqa: BLE001 - a broken reply or connection leaves it in doubt
            raise OutcomeUnknown(f"write request interrupted: {type(exc).__name__}") from None
        try:
            options = await self._poll(_polling_path(reply))
        except Declined as exc:
            raise WriteDeclined(str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - every other ending leaves the write in doubt
            raise OutcomeUnknown(f"{type(exc).__name__}: {str(exc)[:120]}") from None
        message = options.get("message") if isinstance(options, dict) else None
        if message != SAVED:
            raise OutcomeUnknown(f"unexpected save message {str(message)[:60]!r}")

    async def _job(self, url: str, payload: dict[str, Any]) -> Any:
        reply = await self._requests.post_json(url, payload)
        return await self._poll(_polling_path(reply))

    async def _poll(self, path: str) -> Any:
        deadline = self._clock() + POLL_FOR_SECONDS
        while True:
            body = await self._requests.get_json(path)
            if body is not None:
                if not isinstance(body, dict):
                    raise UnexpectedReply("polling reply is not an object")
                if body.get("status") != "success":
                    raise Declined(f"Trane answered status {str(body.get('status'))[:40]!r}")
                return body.get("options")
            if self._clock() >= deadline:
                raise Timeout(f"no answer within {POLL_FOR_SECONDS} s")
            await self._sleep(POLL_EVERY_SECONDS)


def _polling_path(reply: Any) -> str:
    if isinstance(reply, dict) and reply.get("success") is False:
        raise Declined("Trane refused the request")
    result = reply.get("result") if isinstance(reply, dict) else None
    path = result.get("polling_path") if isinstance(result, dict) else None
    if not isinstance(path, str):
        raise UnexpectedReply("no polling_path in Trane's reply")
    return path
