"""Schedule policy: who may write what, when, and what happens around each write.

The envelope (zone write list, setpoint ranges, write cap), the kill switch,
the offline check, optimistic concurrency, the snapshot before each POST,
the read-back after it, revert, the audit trail and the owner's notice.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

import aiohttp

from .login_guard import LoginRefused
from .logs import describe
from .notify import Notifier
from .schedule import (
    GroupInput,
    Range,
    ScheduleFormatError,
    decode,
    diff,
    encode,
    to_groups,
    validate,
    version,
)
from .schedule_client import (
    NotSent,
    OutcomeUnknown,
    ScheduleClient,
    ScheduleJobError,
    WriteDeclined,
)
from .schedule_store import ScheduleStore, SnapshotNotFound
from .schedule_store import Snapshot as StoredSnapshot
from .snapshot import Hold, Snapshot, SystemState
from .trane_client import (
    CloudError,
    CloudRequests,
    NotSignedIn,
    ScheduleEndpoints,
    SessionExpired,
    UnsupportedHouse,
    UntrustedUrl,
)

MAX_WRITES_PER_DAY = 6
MAX_READS_PER_HOUR = 30
HOUR_SECONDS = 3600

_LOGGER = logging.getLogger(__name__)


class WriteResult(StrEnum):
    APPLIED = "applied"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    REJECTED = "rejected"
    REFUSED = "refused"
    FAILED = "failed"
    UNKNOWN = "unknown"


class PreviewResult(StrEnum):
    READY = "ready"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    REJECTED = "rejected"
    REFUSED = "refused"


class ScheduleError(Exception):
    """The call can't be answered at all (unknown zone, failed read). Safe to show."""


@dataclass(frozen=True)
class Envelope:
    write_zones: frozenset[str]
    heat: Range
    cool: Range


@dataclass(frozen=True)
class ScheduleView:
    zone: str
    version: str
    hold: str
    writable: bool
    unwritable_reason: str | None
    limits: dict[str, Any]
    groups: list[dict[str, Any]]


@dataclass(frozen=True)
class PreviewOutcome:
    zone: str
    result: PreviewResult
    live_version: str | None
    detail: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WriteOutcome:
    zone: str
    result: WriteResult
    detail: str
    snapshot_id: str | None = None
    # The live version after the call, when known.
    version: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)


class Cloud(Protocol):
    def cloud(self) -> AbstractAsyncContextManager[CloudRequests]: ...


class Freshness(Protocol):
    snapshot: Snapshot | None

    def fresh_snapshot(self) -> Snapshot | None: ...


class _Ended(Exception):
    """Ends a call early with a result."""

    def __init__(self, result: WriteResult, detail: str, errors: Sequence[str] = ()) -> None:
        super().__init__(detail)
        self.result = result
        self.detail = detail
        self.errors = list(errors)


@dataclass
class _Write:
    """What one apply or revert has done so far, for its audit entry."""

    tool: str
    zone: str
    reason: str
    warnings: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)
    snapshot_id: str | None = None
    live_version: str | None = None
    posted: bool = False


class ScheduleService:
    def __init__(
        self,
        client: Cloud,
        poller: Freshness,
        store: ScheduleStore,
        notifier: Notifier,
        envelope: Envelope,
        clock: Callable[[], float] = time.time,
        schedule_client: Callable[[CloudRequests], ScheduleClient] = ScheduleClient,
    ) -> None:
        self._client = client
        self._poller = poller
        self._store = store
        self._notifier = notifier
        self._envelope = envelope
        self._clock = clock
        self._schedule_client = schedule_client
        self._reads: deque[float] = deque()
        # Applies and reverts run one at a time, so the write cap and the
        # audit file can't be raced.
        self._writing = asyncio.Lock()
        self.counts = dict.fromkeys(WriteResult, 0)

    # --- tools ---------------------------------------------------------------

    async def get_schedule(self, zone: str) -> ScheduleView:
        self._known_zone(zone)
        try:
            async with self._cloud() as requests:
                endpoints = self._endpoints(requests, zone)
                options = await self._read(requests, endpoints, counted=True)
        except _Ended as ended:
            raise ScheduleError(f"{ended.result}: {ended.detail}") from None
        decoded = self._decode(options)
        unwritable = self._unwritable(zone) or decoded.unknown
        return ScheduleView(
            zone=zone,
            version=version(options),
            hold=str(self._hold(zone)),
            writable=unwritable is None,
            unwritable_reason=unwritable,
            limits=self._limits(endpoints).as_dict(),
            groups=to_groups(decoded.week),
        )

    async def preview(
        self, zone: str, groups: Sequence[GroupInput], base_version: str
    ) -> PreviewOutcome:
        self._known_zone(zone)
        warnings = self._warnings(zone)
        try:
            async with self._cloud() as requests:
                endpoints = self._endpoints(requests, zone)
                week, errors = validate(groups, self._limits(endpoints))
                if week is None:
                    return PreviewOutcome(
                        zone, PreviewResult.REJECTED, None, "the week is invalid", errors, warnings
                    )
                options = await self._read(requests, endpoints, counted=True)
        except _Ended as ended:
            if ended.result is WriteResult.REFUSED:
                return PreviewOutcome(zone, PreviewResult.REFUSED, None, ended.detail)
            raise ScheduleError(f"{ended.result}: {ended.detail}") from None
        live = self._decode(options)
        live_version = version(options)
        changes = diff(live.week, week)
        unwritable = self._unwritable(zone) or live.unknown
        if unwritable:
            result, detail = PreviewResult.REFUSED, unwritable
        elif live_version != base_version:
            result, detail = PreviewResult.CONFLICT, "the schedule changed since base_version"
        elif not changes:
            result, detail = PreviewResult.UNCHANGED, "the schedule already matches"
        else:
            result, detail = PreviewResult.READY, "show this diff to the user before applying"
        return PreviewOutcome(zone, result, live_version, detail, [], warnings, changes)

    async def apply(
        self, zone: str, groups: Sequence[GroupInput], base_version: str, reason: str
    ) -> WriteOutcome:
        self._known_zone(zone)
        return await _uncancellable(self._apply_call(zone, groups, base_version, reason))

    async def revert(self, zone: str, snapshot_id: str | None) -> WriteOutcome:
        self._known_zone(zone)
        return await _uncancellable(self._revert_call(zone, snapshot_id))

    async def _apply_call(
        self, zone: str, groups: Sequence[GroupInput], base_version: str, reason: str
    ) -> WriteOutcome:
        async with self._writing:
            write = _Write("apply", zone, reason, warnings=self._warnings(zone))
            try:
                self._check_writes(zone, cap=True)
                async with self._cloud() as requests:
                    outcome = await self._apply(requests, write, groups, base_version)
            except _Ended as ended:
                outcome = self._outcome(write, ended.result, ended.detail, ended.errors)
            await self._finish(write, outcome)
            return outcome

    async def _revert_call(self, zone: str, snapshot_id: str | None) -> WriteOutcome:
        async with self._writing:
            try:
                snapshot = self._store.load_snapshot(zone, snapshot_id)
            except SnapshotNotFound as exc:
                raise ScheduleError(str(exc)) from None
            write = _Write("revert", zone, f"revert {snapshot.id}")
            try:
                self._check_writes(zone, cap=False)
                async with self._cloud() as requests:
                    outcome = await self._revert(requests, write, snapshot)
            except _Ended as ended:
                outcome = self._outcome(write, ended.result, ended.detail, ended.errors)
            await self._finish(write, outcome)
            return outcome

    async def _apply(
        self,
        requests: CloudRequests,
        write: _Write,
        groups: Sequence[GroupInput],
        base_version: str,
    ) -> WriteOutcome:
        endpoints = self._endpoints(requests, write.zone)
        week, errors = validate(groups, self._limits(endpoints))
        if week is None:
            raise _Ended(WriteResult.REJECTED, "the week is invalid", errors)
        options = await self._read(requests, endpoints, counted=True)
        live = self._decode(options)
        write.live_version = version(options)
        if live.unknown:
            raise _Ended(WriteResult.REFUSED, f"zone not writable: {live.unknown}")
        if write.live_version != base_version:
            raise _Ended(WriteResult.CONFLICT, "the schedule changed since base_version")
        target = encode(week, live.scale)
        write.diff = diff(live.week, week)
        if version(target) == write.live_version:
            raise _Ended(WriteResult.UNCHANGED, "the schedule already matches")
        return await self._write(requests, endpoints, write, options, target)

    async def _revert(
        self, requests: CloudRequests, write: _Write, snapshot: StoredSnapshot
    ) -> WriteOutcome:
        endpoints = self._endpoints(requests, write.zone)
        options = await self._read(requests, endpoints, counted=True)
        write.live_version = version(options)
        if write.live_version != snapshot.target_version:
            raise _Ended(
                WriteResult.CONFLICT, f"the schedule changed after snapshot {snapshot.id}'s write"
            )
        before = snapshot.before
        write.diff = diff(self._decode(options).week, self._decode(before).week)
        if version(before) == write.live_version:
            raise _Ended(WriteResult.UNCHANGED, "the schedule already matches")
        return await self._write(requests, endpoints, write, options, before)

    # --- checks --------------------------------------------------------------

    def _known_zone(self, zone: str) -> None:
        snapshot = self._poller.fresh_snapshot() or self._poller.snapshot
        if snapshot is None:
            return  # Not read yet; the cloud lookup decides.
        names = [z.name for z in snapshot.zones]
        if zone not in names:
            raise ScheduleError(f"unknown zone {zone[:40]!r}; zones: {', '.join(names)}")

    def _unwritable(self, zone: str) -> str | None:
        if zone not in self._envelope.write_zones:
            return "zone is not in TRANE_SCHEDULE_WRITE_ZONES"
        if self._store.writes_disabled():
            return "writes are disabled by the writes-disabled file"
        return None

    def _check_writes(self, zone: str, *, cap: bool) -> None:
        unwritable = self._unwritable(zone)
        if unwritable:
            raise _Ended(WriteResult.REFUSED, unwritable)
        snapshot = self._poller.fresh_snapshot()
        if snapshot is None:
            raise _Ended(WriteResult.REFUSED, "no fresh reading of the house")
        if snapshot.system_state is SystemState.OFFLINE:
            raise _Ended(WriteResult.REFUSED, "the thermostat is offline")
        if cap and self._store.posted_applies_last_day() >= MAX_WRITES_PER_DAY:
            raise _Ended(WriteResult.REFUSED, f"{MAX_WRITES_PER_DAY} writes in 24 hours reached")

    def _hold(self, zone: str) -> Hold:
        snapshot = self._poller.fresh_snapshot()
        for z in snapshot.zones if snapshot else ():
            if z.name == zone:
                return z.hold
        return Hold.OTHER

    def _warnings(self, zone: str) -> list[str]:
        if self._hold(zone) is Hold.HOLD:
            return [
                f"{zone} is holding a temperature; the schedule takes effect when the hold ends"
            ]
        return []

    def _limits(self, endpoints: ScheduleEndpoints):
        return endpoints.limits.within(self._envelope.heat, self._envelope.cool)

    # --- cloud ---------------------------------------------------------------

    @asynccontextmanager
    async def _cloud(self) -> AsyncIterator[CloudRequests]:
        try:
            async with self._client.cloud() as requests:
                yield requests
        except LoginRefused as exc:
            raise _Ended(WriteResult.REFUSED, f"sign-in blocked: {describe(exc)}") from None
        except NotSignedIn as exc:
            raise _Ended(WriteResult.REFUSED, str(exc)) from None

    def _endpoints(self, requests: CloudRequests, zone: str) -> ScheduleEndpoints:
        try:
            schedules = requests.schedules()
        except UnsupportedHouse as exc:
            raise _Ended(WriteResult.REFUSED, str(exc)) from None
        if zone not in schedules:
            raise ScheduleError(f"unknown zone {zone[:40]!r}; zones: {', '.join(schedules)}")
        endpoints = schedules[zone]
        if endpoints is None:
            raise _Ended(WriteResult.REFUSED, f"{zone} has no usable schedule feature")
        return endpoints

    async def _read(self, requests: CloudRequests, endpoints: ScheduleEndpoints, counted: bool):
        now = self._clock()
        while self._reads and now - self._reads[0] >= HOUR_SECONDS:
            self._reads.popleft()
        if counted and len(self._reads) >= MAX_READS_PER_HOUR:
            raise _Ended(WriteResult.REFUSED, f"{MAX_READS_PER_HOUR} schedule reads in an hour")
        self._reads.append(now)
        try:
            return await self._schedule_client(requests).read(endpoints)
        except SessionExpired:
            raise _Ended(
                WriteResult.REFUSED, "Trane session expired; the next poll signs in again"
            ) from None
        except (
            UntrustedUrl,
            CloudError,
            ScheduleJobError,
            TimeoutError,
            aiohttp.ClientError,
            ValueError,
        ) as exc:
            raise _Ended(WriteResult.FAILED, f"schedule read failed: {describe(exc)}") from None

    @staticmethod
    def _decode(options: Any):
        try:
            return decode(options)
        except ScheduleFormatError as exc:
            raise ScheduleError(f"Trane's schedule is in an unexpected shape: {exc}") from None

    async def _write(
        self,
        requests: CloudRequests,
        endpoints: ScheduleEndpoints,
        write: _Write,
        live_options: Any,
        target: dict[str, Any],
    ) -> WriteOutcome:
        target_version = version(target)
        try:
            write.snapshot_id = self._store.save_snapshot(
                write.zone, live_options, write.live_version or "", target_version
            )
        except OSError as exc:
            raise _Ended(WriteResult.REFUSED, f"snapshot not saved: {describe(exc)}") from None
        # Checked again: the lock wait and the read can take a while.
        if self._store.writes_disabled():
            raise _Ended(WriteResult.REFUSED, "writes are disabled by the writes-disabled file")
        try:
            # Recorded before the POST, so the write cap counts it even if the
            # process dies before the result line.
            self._store.append_audit(
                {
                    "tool": write.tool,
                    "zone": write.zone,
                    "phase": "sending",
                    "posted": True,
                    "snapshot_id": write.snapshot_id,
                }
            )
        except OSError as exc:
            raise _Ended(WriteResult.REFUSED, f"audit not written: {describe(exc)}") from None
        client = self._schedule_client(requests)
        write.posted = True
        try:
            await client.write(endpoints, target)
        except NotSent as exc:
            write.posted = False
            result = WriteResult.REFUSED if exc.session_expired else WriteResult.FAILED
            return self._outcome(write, result, f"not written: {exc}")
        except WriteDeclined as exc:
            return self._outcome(write, WriteResult.FAILED, f"Trane declined the write: {exc}")
        except OutcomeUnknown as exc:
            return self._outcome(write, WriteResult.UNKNOWN, f"write outcome unknown: {exc}")
        try:
            after = await self._read(requests, endpoints, counted=False)
        except _Ended as ended:
            return self._outcome(write, WriteResult.UNKNOWN, f"saved; read-back: {ended.detail}")
        write.live_version = version(after)
        if write.live_version != target_version:
            return self._outcome(write, WriteResult.UNKNOWN, "saved, but the read-back differs")
        return self._outcome(write, WriteResult.APPLIED, "saved and read back")

    # --- results -------------------------------------------------------------

    @staticmethod
    def _outcome(
        write: _Write, result: WriteResult, detail: str, errors: Sequence[str] = ()
    ) -> WriteOutcome:
        return WriteOutcome(
            zone=write.zone,
            result=result,
            detail=detail,
            snapshot_id=write.snapshot_id,
            version=write.live_version,
            errors=list(errors),
            warnings=write.warnings,
            diff=write.diff,
        )

    async def _finish(self, write: _Write, outcome: WriteOutcome) -> None:
        self.counts[outcome.result] += 1
        entry = {
            "phase": "result",
            "tool": write.tool,
            "zone": write.zone,
            "reason": write.reason[:200],
            "result": str(outcome.result),
            "detail": outcome.detail[:200],
            "posted": write.posted,
            "snapshot_id": write.snapshot_id,
            "version": outcome.version,
            "diff": outcome.diff,
        }
        try:
            self._store.append_audit(entry)
        except OSError as exc:
            _LOGGER.error(
                "Schedule audit not written",
                extra={"event": "audit_failed", "error": describe(exc)},
            )
        _LOGGER.info(
            "Schedule %s: %s",
            write.tool,
            outcome.result,
            extra={
                "event": "schedule_write",
                "tool": write.tool,
                "zone": write.zone,
                "result": str(outcome.result),
                "posted": write.posted,
                "snapshot_id": write.snapshot_id,
                "detail": outcome.detail[:200],
            },
        )
        if write.posted:
            await self._notifier.send(
                f"{write.zone} schedule {write.tool}: {outcome.result}",
                _notice(write, outcome),
            )


def _notice(write: _Write, outcome: WriteOutcome) -> str:
    lines = [
        f"{write.tool} on {write.zone}: {outcome.result} ({outcome.detail})",
        f"Reason: {write.reason}",
        f"Snapshot: {write.snapshot_id} (revert_schedule restores it)",
        *(outcome.diff or ["(no changes)"]),
    ]
    return "\n".join(lines)


async def _uncancellable(coro):
    """Run a write to its end even if the caller goes away.

    A client timeout or disconnect cancels the MCP request; the POST, the
    read-back, the audit line and the notice must still happen.
    """
    return await asyncio.shield(asyncio.ensure_future(coro))
