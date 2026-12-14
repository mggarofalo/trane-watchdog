"""The only module that touches the `nexia` library and its session.

It owns the Trane Home session: every sign-in goes through the login guard,
including the ones the library starts on its own after an HTTP 302, and every
raw Trane string becomes a closed value here. Schedule requests borrow the
signed-in session under the same lock, but never sign in.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeVar

import aiohttp
from nexia.const import BRAND_TRANE, UNIT_FAHRENHEIT
from nexia.home import LoginFailedException, NexiaHome
from yarl import URL

from .config import Config
from .login_guard import CredentialsRejected, LoginGuard, SignInResult
from .schedule import Limits, Range
from .snapshot import Hold, Read, Snapshot, SystemState, ZoneMode, ZoneSnapshot

DEVICE_NAME = "trane-watchdog"
# Schedule requests may only go here. Trane's root is www.tranehome.com; the
# polling paths it hands out have been seen on www.mynexia.com.
TRUSTED_HOSTS = frozenset({"www.tranehome.com", "www.mynexia.com"})
REQUEST_TIMEOUT_SECONDS = 20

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


class SessionExpired(Exception):
    """Trane redirected a schedule request to sign-in. Nothing was signed in."""


class UntrustedUrl(Exception):
    """A schedule URL is not HTTPS on a trusted Trane host. It was not requested."""


class CloudError(Exception):
    """Trane answered a schedule request with an HTTP error status."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status} on a schedule request")
        self.status = status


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

    @asynccontextmanager
    async def cloud(self) -> AsyncIterator[CloudRequests]:
        """Hold the cloud lock and lend the signed-in session for schedule requests.

        Raises CredentialsRejected when the guard is latched and NotSignedIn
        when there is no session; neither sends a request.
        """
        async with self._cloud:
            if self._guard.blocked():
                raise CredentialsRejected(
                    "Trane rejected these credentials; change them and restart"
                )
            home = self._home
            if home.mobile_id is None or home.house_id is None or home.thermostats is None:
                raise NotSignedIn("no Trane Home session yet; the next poll signs in")
            yield CloudRequests(home)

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


@dataclass(frozen=True)
class ScheduleEndpoints:
    zone: str
    read_url: str
    write_url: str
    limits: Limits


class CloudRequests:
    """Schedule requests on the signed-in session: trusted hosts only, no redirects.

    Deliberately not the library's post_url/_get_url: those sign in again
    after a 302, and aiohttp would follow a POST redirect carrying the API key.
    """

    def __init__(self, home: NexiaHome) -> None:
        self._home = home

    def schedules(self) -> Mapping[str, ScheduleEndpoints | None]:
        """Each zone's schedule endpoints by zone name; None when the zone has none."""
        thermostats = self._home.thermostats or []
        if len(thermostats) != 1:
            raise UnsupportedHouse(f"expected one thermostat, found {len(thermostats)}")
        return {zone.get_name(): _endpoints(zone) for zone in thermostats[0].zones}

    async def post_json(self, url: str, payload: dict[str, Any]) -> Any:
        return await self._request("POST", url, payload)

    async def get_json(self, url: str) -> Any:
        return await self._request("GET", url, None)

    async def _request(self, method: str, url: str, payload: dict[str, Any] | None) -> Any:
        _check_trusted(url)
        home = self._home
        send = home.session.post if method == "POST" else home.session.get
        kwargs: dict[str, Any] = {
            "headers": home._api_key_headers(),
            "allow_redirects": False,
            "timeout": aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
        }
        if payload is not None:
            kwargs["json"] = payload
        async with await send(url, **kwargs) as response:
            if 300 <= response.status < 400:
                raise SessionExpired(f"HTTP {response.status} on a schedule request")
            _check_trusted(str(response.url))
            if response.status >= 400:
                raise CloudError(response.status)
            return await response.json(content_type=None)


def _check_trusted(url: str) -> None:
    parsed = URL(url)
    if parsed.scheme != "https" or parsed.host not in TRUSTED_HOSTS or parsed.port != 443:
        # Never put the URL itself in the message: polling paths aren't logged.
        raise UntrustedUrl(f"refused a schedule URL on host {str(parsed.host)[:60]!r}")


def _endpoints(zone) -> ScheduleEndpoints | None:
    schedule = zone._get_zone_features_or_none("schedule")
    thermostat = zone._get_zone_features_or_none("thermostat")
    if not schedule or not thermostat:
        return None
    try:
        actions = schedule["actions"]
        return ScheduleEndpoints(
            zone=zone.get_name(),
            read_url=str(actions["get_active_schedule"]["href"]),
            write_url=str(actions["set_active_schedule"]["href"]),
            limits=Limits(
                heat=Range(
                    _whole(thermostat["setpoint_heat_min"]), _whole(thermostat["setpoint_heat_max"])
                ),
                cool=Range(
                    _whole(thermostat["setpoint_cool_min"]), _whole(thermostat["setpoint_cool_max"])
                ),
                min_gap=_whole(thermostat["setpoint_delta"]),
                max_periods=_whole(schedule["max_periods_per_day"]),
                name_len=_whole(schedule["max_period_name_length"]),
            ),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _whole(value: Any) -> int:
    number = float(value)
    if not number.is_integer():
        raise ValueError(f"{value!r} is not whole")
    return int(number)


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
