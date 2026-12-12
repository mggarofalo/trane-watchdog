"""Entry point: validate config, then poll until SIGTERM or SIGINT."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

import aiohttp

from . import VERSION, logs, telemetry
from .config import Config, ConfigError, load
from .login_guard import LoginGuard
from .poller import Poller
from .trane_client import GuardedNexiaHome, TraneClient

_LOGGER = logging.getLogger("trane_watchdog")


def main() -> int:
    logs.setup()
    try:
        config = load(os.environ)
    except ConfigError as exc:
        # Before any sign-in: the one place the process may exit by itself.
        _LOGGER.error(str(exc), extra={"event": "config_invalid"})
        return 2
    _LOGGER.info(
        "Starting trane-watchdog",
        extra={"event": "start", "version": VERSION, "poll_interval": config.poll_interval},
    )
    asyncio.run(run(config))
    return 0


async def run(config: Config) -> None:
    guard = LoginGuard(config.ledger_path, config.salt_path, config.username, config.password)
    provider = telemetry.meter_provider([telemetry.otlp_reader()])
    try:
        async with aiohttp.ClientSession() as session:
            home = GuardedNexiaHome(session, config, guard)
            poller = Poller(TraneClient(home, guard), config.poll_interval)
            telemetry.register(provider.get_meter("trane_watchdog"), poller, guard)

            task = asyncio.current_task()
            assert task is not None
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, task.cancel)
            try:
                await poller.run()
            except asyncio.CancelledError:
                _LOGGER.info("Stopping", extra={"event": "stop"})
    finally:
        provider.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
