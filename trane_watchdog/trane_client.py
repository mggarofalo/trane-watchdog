"""The only module that touches the `nexia` library, and only to read.

It owns the Trane Home session: every sign-in goes through the login guard,
including the ones the library starts on its own after an HTTP 302, and every
raw Trane string becomes a closed value here.
"""

from __future__ import annotations

import asyncio
import logging
from enum import StrEnum
from typing import TypeVar

import aiohttp
from nexia.const import BRAND_TRANE, UNIT_FAHRENHEIT
from nexia.home import LoginFailedException, NexiaHome

from .config import Config
from .login_guard import CredentialsRejected, LoginGuard, SignInResult
from .snapshot import Hold, Read, Snapshot, SystemState, ZoneMode, ZoneSnapshot

DEVICE_NAME = "trane-watchdog"

_LOGGER = logging.getLogger(__name__)

_SYSTEM_STATES = {
    "HEATING": SystemState.HEATING,
    "COOLING": SystemState.COOLING,
    "WAITING...": SystemState.WAITING,
    "SYSTEM IDLE": SystemState.IDLE,
    "SYSTEM OFF": SystemState.OFF,
    "NOT CONNECTED": SystemState.OFFLINE,
}
_ZONE_MODES = {
    "AUTO": ZoneMode.AUTO,
    "HEAT": ZoneMode.HEAT,
    "COOL": ZoneMode.COOL,
    "OFF": ZoneMode.OFF,
}

E = TypeVar("E", bound=StrEnum)


class UnsupportedHouse(Exception):
    """The house isn't one thermostat in Fahrenheit."""


class NotSignedIn(Exception):
    """A read finished without a session, so it proves nothing."""


class GuardedNexiaHome(NexiaHome):
    """NexiaHome whose every sign-in is guarded, and its outcome recorded."""

    def __init__(self, session: aiohttp.ClientSession, config: Config, guard: LoginGuard) -> None:
        super().__init__(
            session,
            username=config.username,
            password=config.password,
            device_name=DEVICE_NAME,
            brand=BRAND_TRANE,
            state_file=config.state_file,
        )
        self._guard = guard

    async def login(self) -> None:
        # The library calls this itself when a request is redirected, so the
        # guard sees those sign-ins too.
        self._guard.acquire()
        _LOGGER.info("Signing in to Trane Home", extra={"event": "sign_in"})
        try:
            await super().login()
        except Exception as exc:
            if _is_rejection(exc):
                self._reject(_reason(exc))
            # No verdict (5xx, timeout, connection error): not a failed sign-in.
            self._guard.record(SignInResult.ERROR)
            raise
        self._guard.record(SignInResult.OK)
        _LOGGER.info("Signed in to Trane Home", extra={"event": "signed_in"})

    def _reject(self, reason: str) -> None:
        self._guard.record(SignInResult.REJECTED)
        _LOGGER.error(
            "Trane Home rejected the sign-in; these credentials won't be tried again",
            extra={"event": "sign_in_rejected", "reason": reason},
        )
        raise CredentialsRejected(f"sign-in rejected ({reason})") from None


def _is_rejection(exc: Exception) -> bool:
    """Anything that isn't clearly the server's fault counts as a rejection."""
    if isinstance(exc, LoginFailedException | ValueError):
        return True
    return isinstance(exc, aiohttp.ClientResponseError) and 400 <= exc.status < 500


def _reason(exc: Exception) -> str:
    if isinstance(exc, aiohttp.ClientResponseError):
        return f"HTTP {exc.status}"
    return type(exc).__name__


class TraneClient:
    def __init__(self, home: NexiaHome, guard: LoginGuard) -> None:
        self._home = home
        self._guard = guard
        self._mapper = SnapshotMapper()
        # One conversation with the Trane cloud at a time, so two callers never
        # race on the shared session or start overlapping sign-ins.
        self._cloud = asyncio.Lock()

    async def read(self) -> Read:
        """Read the house once. Raises LoginRefused, NotSignedIn, UnsupportedHouse or I/O errors."""
        async with self._cloud:
            return await self._read()

    async def _read(self) -> Read:
        if self._guard.blocked():
            raise CredentialsRejected("Trane rejected these credentials; change them and restart")
        home = self._home
        # Without a house id the library would cache a broken update URL.
        if home.mobile_id is None or home.house_id is None:
            await home.login()
        data = await home.update()
        # update() also returns None when it never sent a request.
        if home.mobile_id is None or home.thermostats is None:
            raise NotSignedIn("the read finished without a Trane Home session")
        return Read(snapshot=self._mapper.map(home), modified=data is not None)


class SnapshotMapper:
    """Map a loaded NexiaHome to a Snapshot, warning once per unknown raw string."""

    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def map(self, home: NexiaHome) -> Snapshot:
        thermostats = home.thermostats or []
        if len(thermostats) != 1:
            raise UnsupportedHouse(f"expected one thermostat, found {len(thermostats)}")
        thermostat = thermostats[0]
        unit = thermostat.get_unit()
        if unit != UNIT_FAHRENHEIT:
            raise UnsupportedHouse(f"temperature unit {unit!r} is unsupported; only F is")

        return Snapshot(
            system_state=self._closed(
                "system_state",
                thermostat.get_system_status(),
                _SYSTEM_STATES,
                SystemState.OTHER,
            ),
            outdoor_temperature=(
                thermostat.get_outdoor_temperature()
                if thermostat.has_outdoor_temperature()
                else None
            ),
            indoor_humidity=(
                thermostat.get_relative_humidity() if thermostat.has_relative_humidity() else None
            ),
            compressor_speed=float(thermostat.get_current_compressor_speed()),
            zones=tuple(self._zone(zone) for zone in thermostat.zones),
        )

    def _zone(self, zone) -> ZoneSnapshot:
        return ZoneSnapshot(
            name=zone.get_name(),
            temperature=float(zone.get_temperature()),
            heat_setpoint=float(zone.get_heating_setpoint()),
            cool_setpoint=float(zone.get_cooling_setpoint()),
            mode=self._closed("zone_mode", zone.get_current_mode(), _ZONE_MODES, ZoneMode.OTHER),
            hold=self._hold(zone),
            calling=bool(zone.is_calling()),
        )

    def _hold(self, zone) -> Hold:
        if zone.is_in_permanent_hold():
            return Hold.HOLD
        status = zone.get_setpoint_status()
        if "schedule" in status.lower():
            return Hold.SCHEDULE
        self._unknown("zone_hold", status)
        return Hold.OTHER

    def _closed(self, field: str, raw: str, table: dict[str, E], other: E) -> E:
        value = table.get(str(raw).strip().upper())
        if value is None:
            self._unknown(field, raw)
            return other
        return value

    def _unknown(self, field: str, raw: object) -> None:
        key = (field, str(raw))
        if key in self._seen:
            return
        self._seen.add(key)
        _LOGGER.warning(
            "Unknown value from Trane Home; mapped to other",
            extra={"event": "unknown_value", "field": field, "raw": str(raw)[:200]},
        )
