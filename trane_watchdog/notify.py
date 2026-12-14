"""Owner notices through ntfy, on a session of their own, never the Trane one."""

from __future__ import annotations

import logging

import aiohttp

TIMEOUT_SECONDS = 10

_LOGGER = logging.getLogger(__name__)


class Notifier:
    def __init__(self, session: aiohttp.ClientSession, url: str | None) -> None:
        self._session = session
        self._url = url

    async def send(self, title: str, body: str) -> None:
        """Post one plain-text notice. Failures are logged, never raised."""
        if self._url is None:
            return
        try:
            async with await self._session.post(
                self._url,
                data=body.encode(),
                # HTTP headers are Latin-1; keep the title plain.
                headers={"Title": title.encode("ascii", "replace").decode(), "Tags": "thermometer"},
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
            ) as response:
                response.raise_for_status()
        except aiohttp.ClientResponseError as exc:
            # Its text holds the URL, and the URL holds the topic: log the status only.
            _LOGGER.warning(
                "Notice not delivered",
                extra={"event": "notice_failed", "error": f"HTTP {exc.status}"},
            )
        except Exception as exc:  # noqa: BLE001 - a lost notice must not change a write's result
            _LOGGER.warning(
                "Notice not delivered",
                extra={"event": "notice_failed", "error": type(exc).__name__},
            )
