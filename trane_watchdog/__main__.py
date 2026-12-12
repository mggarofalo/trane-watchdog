"""Entry point: validate config, then poll (and serve agents) until SIGTERM or SIGINT."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

import aiohttp

from . import VERSION, logs, mcp_server, telemetry
from .config import Config, ConfigError, load
from .login_guard import LoginGuard
from .notify import Notifier
from .poller import Poller
from .schedule_service import Envelope, ScheduleService
from .schedule_store import ScheduleStore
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
        extra={
            "event": "start",
            "version": VERSION,
            "poll_interval": config.poll_interval,
            "agent_access": config.mcp_token is not None,
            "write_zones": sorted(config.write_zones),
        },
    )
    asyncio.run(run(config))
    return 0


async def run(config: Config) -> None:
    guard = LoginGuard(config.ledger_path, config.salt_path, config.username, config.password)
    provider = telemetry.meter_provider([telemetry.otlp_reader()])
    try:
        # The notice session is separate, so nothing Trane's session carries
        # (cookies, API key) can reach ntfy.
        async with aiohttp.ClientSession() as session, aiohttp.ClientSession() as notices:
            home = GuardedNexiaHome(session, config, guard)
            client = TraneClient(home, guard)
            poller = Poller(client, config.poll_interval)
            schedules = ScheduleService(
                client,
                poller,
                ScheduleStore(config.data_dir),
                Notifier(notices, config.ntfy_url),
                Envelope(config.write_zones, config.heat_range, config.cool_range),
            )
            telemetry.register(
                provider.get_meter("trane_watchdog"), poller, guard, schedules.counts
            )
            jobs = [poller.run()]
            if config.mcp_token is not None:
                app = mcp_server.build_app(schedules, config.mcp_token, config.mcp_allowed_hosts)
                jobs.append(mcp_server.serve(mcp_server.uvicorn_server(app)))

            task = asyncio.current_task()
            assert task is not None
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, task.cancel)
            tasks = [asyncio.create_task(job) for job in jobs]
            try:
                await asyncio.gather(*tasks)
            except asyncio.CancelledError:
                _LOGGER.info("Stopping", extra={"event": "stop"})
                # gather gives up as soon as one task is cancelled; wait for
                # every task, so the MCP server finishes its own shutdown. A
                # second cancel would cut that shutdown short.
                for job_task in tasks:
                    if not job_task.done() and not job_task.cancelling():
                        job_task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        provider.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
