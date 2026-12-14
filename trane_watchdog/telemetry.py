"""The only module that touches OpenTelemetry: every metric the watchdog exports.

All instruments are observable. Their callbacks read the poller and the login
guard at export time, so a stale snapshot simply yields no observations and
the series stop, instead of a synchronous gauge repeating its last value.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.metrics import CallbackOptions, Meter, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

from . import VERSION
from .login_guard import LoginGuard, SignInResult
from .poller import Poller, PollResult
from .schedule_service import WriteResult
from .snapshot import Hold, SystemState, ZoneMode

SERVICE_NAME = "trane-watchdog"
# Fixed, so Prometheus's `instance` label survives restarts; the SDK would
# otherwise make up a new one per process.
SERVICE_INSTANCE_ID = "homelab"
EXPORT_INTERVAL_MILLIS = 60_000

_LOGGER = logging.getLogger(__name__)


def otlp_reader() -> MetricReader:
    """Push over OTLP/HTTP; endpoint and headers come from OTEL_EXPORTER_OTLP_*."""
    return PeriodicExportingMetricReader(
        OTLPMetricExporter(), export_interval_millis=EXPORT_INTERVAL_MILLIS
    )


def meter_provider(readers: Sequence[MetricReader]) -> MeterProvider:
    resource = Resource.create(
        {
            "service.name": SERVICE_NAME,
            "service.instance.id": SERVICE_INSTANCE_ID,
            "service.version": VERSION,
        }
    )
    # Shut down explicitly in __main__, so the final export happens once.
    return MeterProvider(metric_readers=readers, resource=resource, shutdown_on_exit=False)


def register(
    meter: Meter, poller: Poller, guard: LoginGuard, writes: Mapping[WriteResult, int]
) -> None:
    """Create every instrument. Names are the final Prometheus names; units stay empty.

    `writes` is the schedule service's live count of write results.
    """
    Instruments(poller, guard, writes).register(meter)


class Instruments:
    def __init__(
        self, poller: Poller, guard: LoginGuard, writes: Mapping[WriteResult, int]
    ) -> None:
        self._poller = poller
        self._guard = guard
        self._writes = writes

    def register(self, meter: Meter) -> None:
        gauges = {
            "trane_zone_temperature_fahrenheit": self._zone_temperature,
            "trane_zone_setpoint_fahrenheit": self._zone_setpoint,
            "trane_zone_mode": self._zone_mode,
            "trane_zone_calling": self._zone_calling,
            "trane_zone_hold": self._zone_hold,
            "trane_system_state": self._system_state,
            "trane_outdoor_temperature_fahrenheit": self._outdoor_temperature,
            "trane_indoor_humidity_ratio": self._indoor_humidity,
            "trane_compressor_speed_ratio": self._compressor_speed,
            "trane_poll_last_success_timestamp_seconds": self._last_success,
            "trane_login_blocked": self._login_blocked,
        }
        for name, callback in gauges.items():
            meter.create_observable_gauge(name, callbacks=[callback])
        meter.create_observable_counter("trane_polls_total", callbacks=[self._polls])
        meter.create_observable_counter("trane_logins_total", callbacks=[self._logins])
        meter.create_observable_counter(
            "trane_schedule_writes_total", callbacks=[self._schedule_writes]
        )

    # Domain metrics: nothing when the snapshot is stale.

    def _zone_temperature(self, _: CallbackOptions) -> Iterable[Observation]:
        for zone in self._zones():
            yield Observation(zone.temperature, {"zone": zone.name})

    def _zone_setpoint(self, _: CallbackOptions) -> Iterable[Observation]:
        for zone in self._zones():
            yield Observation(zone.heat_setpoint, {"zone": zone.name, "kind": "heat"})
            yield Observation(zone.cool_setpoint, {"zone": zone.name, "kind": "cool"})

    def _zone_calling(self, _: CallbackOptions) -> Iterable[Observation]:
        for zone in self._zones():
            yield Observation(int(zone.calling), {"zone": zone.name})

    def _zone_mode(self, _: CallbackOptions) -> Iterable[Observation]:
        for zone in self._zones():
            for mode in ZoneMode:
                yield Observation(int(zone.mode is mode), {"zone": zone.name, "mode": mode.value})

    def _zone_hold(self, _: CallbackOptions) -> Iterable[Observation]:
        for zone in self._zones():
            for hold in Hold:
                yield Observation(int(zone.hold is hold), {"zone": zone.name, "hold": hold.value})

    def _system_state(self, _: CallbackOptions) -> Iterable[Observation]:
        snapshot = self._poller.fresh_snapshot()
        if snapshot is None:
            return
        for state in SystemState:
            yield Observation(int(snapshot.system_state is state), {"state": state.value})

    def _outdoor_temperature(self, _: CallbackOptions) -> Iterable[Observation]:
        yield from self._system_value("outdoor_temperature")

    def _indoor_humidity(self, _: CallbackOptions) -> Iterable[Observation]:
        yield from self._system_value("indoor_humidity")

    def _compressor_speed(self, _: CallbackOptions) -> Iterable[Observation]:
        yield from self._system_value("compressor_speed")

    def _zones(self):
        snapshot = self._poller.fresh_snapshot()
        return () if snapshot is None else snapshot.zones

    def _system_value(self, attr: str) -> Iterable[Observation]:
        snapshot = self._poller.fresh_snapshot()
        value = None if snapshot is None else getattr(snapshot, attr)
        if value is not None:
            yield Observation(value)

    # Watchdog health: always exported.

    def _last_success(self, _: CallbackOptions) -> Iterable[Observation]:
        yield Observation(self._poller.last_success)

    def _polls(self, _: CallbackOptions) -> Iterable[Observation]:
        counts = dict(self._poller.counts)
        for result in PollResult:
            yield Observation(counts[result], {"result": result.value})

    def _login_blocked(self, _: CallbackOptions) -> Iterable[Observation]:
        try:
            blocked = self._guard.blocked()
        except OSError as exc:
            # Unknown. Sign-in fails on the same error, so Polls Failing reports it.
            _LOGGER.warning("Sign-in ledger unreadable", extra={"error": type(exc).__name__})
            blocked = False
        yield Observation(int(blocked))

    def _logins(self, _: CallbackOptions) -> Iterable[Observation]:
        try:
            totals = self._guard.totals()
        except OSError as exc:
            _LOGGER.warning("Sign-in ledger unreadable", extra={"error": type(exc).__name__})
            return
        for result in SignInResult:
            yield Observation(totals[result.value], {"result": result.value})

    def _schedule_writes(self, _: CallbackOptions) -> Iterable[Observation]:
        counts = dict(self._writes)
        for result in WriteResult:
            yield Observation(counts[result], {"result": result.value})
