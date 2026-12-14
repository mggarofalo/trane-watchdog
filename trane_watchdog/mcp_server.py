"""Agent access: the schedule tools over MCP streamable HTTP, behind a bearer token.

Stateless, JSON responses, on port 8787. uvicorn runs inside the watchdog's
event loop without its own signal handlers, so SIGTERM still stops the whole
process through `__main__`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import socket
from collections.abc import Iterator, Sequence
from typing import Annotated

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from . import VERSION
from .logs import describe
from .schedule import DAYS, GroupInput, PeriodInput
from .schedule_service import (
    PreviewOutcome,
    ScheduleError,
    ScheduleService,
    ScheduleView,
    WriteOutcome,
)

HOST = "0.0.0.0"  # noqa: S104 - in a container; Compose decides which LAN address reaches it
PORT = 8787
PATH = "/mcp"
STOP_SECONDS = 5

_LOGGER = logging.getLogger(__name__)

INSTRUCTIONS = """\
Reads and edits the weekly heating and cooling schedules of the user's Trane
thermostat zones. Act only on the user's instruction: never change a schedule
on your own initiative. To change one: call get_schedule, build the full week,
call preview_schedule, show the user the preview's diff, and call
apply_schedule only for the change the user asked for. Every write is
announced to the owner and can be undone with revert_schedule."""

APPLY_RULE = (
    "Apply only a change the user asked for, after showing them the preview diff "
    "from preview_schedule. Never apply a change on your own initiative."
)


class PeriodModel(BaseModel):
    name: Annotated[str, Field(description="Period name, e.g. Home, Away, Sleep")]
    start: Annotated[str, Field(description="Start time HH:MM, on a 15-minute grid")]
    heat: Annotated[int, Field(description="Heat setpoint, whole degrees F")]
    cool: Annotated[int, Field(description="Cool setpoint, whole degrees F")]


class GroupModel(BaseModel):
    days: Annotated[list[str], Field(description=f"Days sharing these periods, from {DAYS}")]
    periods: Annotated[list[PeriodModel], Field(description="Periods in start order")]


Zone = Annotated[str, Field(description="Zone name, e.g. Basement")]
Groups = Annotated[
    list[GroupModel],
    Field(description="The whole week: every day SUN..SAT exactly once, across the groups"),
]
BaseVersion = Annotated[str, Field(description="The version returned by get_schedule")]


def build_server(service: ScheduleService) -> MCPServer:
    server = MCPServer(
        "trane-watchdog", version=VERSION, instructions=INSTRUCTIONS, log_level="WARNING"
    )

    @server.tool(
        description=(
            "Read a zone's weekly schedule: day groups of periods (start HH:MM, heat and "
            "cool setpoints), its version, whether it is writable, and the allowed limits."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def get_schedule(zone: Zone) -> ScheduleView:
        return await _call(service.get_schedule(zone))

    @server.tool(
        description=(
            "Check a proposed week against the live schedule without writing anything. "
            "Returns result (ready, unchanged, conflict, rejected, refused), every "
            "validation error, warnings and the diff. Show the diff to the user before "
            "calling apply_schedule."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def preview_schedule(
        zone: Zone, groups: Groups, base_version: BaseVersion
    ) -> PreviewOutcome:
        return await _call(service.preview(zone, _groups(groups), base_version))

    @server.tool(
        description=(
            f"Write a zone's weekly schedule. {APPLY_RULE} Returns result (applied, "
            "unchanged, conflict, rejected, refused, failed, unknown), the diff and the "
            "snapshot_id that revert_schedule restores. Never retry an unknown result; "
            "call get_schedule and tell the user."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
        ),
    )
    async def apply_schedule(
        zone: Zone,
        groups: Groups,
        base_version: BaseVersion,
        reason: Annotated[str, Field(description="The user's request, in a sentence")],
    ) -> WriteOutcome:
        return await _call(service.apply(zone, _groups(groups), base_version, reason))

    @server.tool(
        description=(
            "Restore the schedule a zone had before one of the watchdog's writes (the "
            f"latest by default). {APPLY_RULE} Returns the same shape as apply_schedule; "
            "conflict means the schedule changed after that write."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
        ),
    )
    async def revert_schedule(
        zone: Zone,
        snapshot_id: Annotated[
            str | None, Field(description="A snapshot_id from apply_schedule; latest if omitted")
        ] = None,
    ) -> WriteOutcome:
        return await _call(service.revert(zone, snapshot_id))

    return server


async def _call(coro):
    try:
        return await coro
    except ScheduleError as exc:
        raise ToolError(str(exc)) from None


def _groups(groups: Sequence[GroupModel]) -> list[GroupInput]:
    return [
        GroupInput(
            days=list(g.days),
            periods=[PeriodInput(p.name, p.start, p.heat, p.cool) for p in g.periods],
        )
        for g in groups
    ]


def build_app(service: ScheduleService, token: str, allowed_hosts: Sequence[str]) -> ASGIApp:
    app = build_server(service).streamable_http_app(
        streamable_http_path=PATH,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(allowed_hosts),
            allowed_origins=[],
        ),
    )
    return BearerAuth(app, token)


class BearerAuth:
    """Answer 401 to any HTTP request without `Authorization: Bearer <token>`."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._authorized(scope):
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"text/plain"),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b"unauthorized"})
            return
        await self._app(scope, receive, send)

    def _authorized(self, scope: Scope) -> bool:
        supplied = b""
        for name, value in scope.get("headers", ()):
            if name == b"authorization":
                supplied = value
                break
        return hmac.compare_digest(supplied, self._expected)


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # __main__ owns SIGTERM and SIGINT; uvicorn's handlers would replace them.
        yield


def uvicorn_server(app: ASGIApp, port: int = PORT) -> uvicorn.Server:
    config = uvicorn.Config(
        app,
        host=HOST,
        port=port,
        log_config=None,
        access_log=False,
        lifespan="on",
        server_header=False,
    )
    return _Server(config)


async def serve(server: uvicorn.Server) -> None:
    """Serve until cancelled, then stop accepting and give requests a moment to end.

    A failure here is logged and ends agent access only; polling goes on.
    """
    try:
        sock = _bind(server.config.host, server.config.port)
    except OSError as exc:
        _LOGGER.error(
            "Agent access not started", extra={"event": "mcp_failed", "error": describe(exc)}
        )
        return
    task = asyncio.create_task(_run(server, sock))
    _LOGGER.info(
        "Agent access listening", extra={"event": "mcp_listening", "port": server.config.port}
    )
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        server.should_exit = True
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.wait_for(task, STOP_SECONDS)
        raise
    except Exception as exc:  # noqa: BLE001 - agent access may fail; polling must not
        _LOGGER.error("Agent access stopped", extra={"event": "mcp_failed", "error": describe(exc)})
    finally:
        sock.close()


async def _run(server: uvicorn.Server, sock: socket.socket) -> None:
    try:
        await server.serve(sockets=[sock])
    except SystemExit:
        # uvicorn exits the process on a startup failure; inside a task that
        # would stop the event loop and the poller with it.
        raise RuntimeError("uvicorn stopped during startup") from None


def _bind(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    return sock
