"""Zone schedules: the shape agents see, Trane's wire format, validation and diffs.

Pure: no I/O, no Trane client, no MCP. The codec here is the only code that
knows the wire format (minutes after midnight, `value.heat`/`value.cool`,
days SUN..SAT).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

DAYS = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
GRID_MINUTES = 15
MINUTES_PER_DAY = 24 * 60

_OPTION_KEYS = {"temperature_scale", "days"}
_DAY_KEYS = {"name", "periods"}
_PERIOD_KEYS = {"name", "time", "value"}
_VALUE_KEYS = {"heat", "cool"}
_START = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ScheduleFormatError(ValueError):
    """The wire schedule isn't shaped the way the codec understands at all."""


@dataclass(frozen=True)
class Period:
    name: str
    start: int  # minutes after midnight
    heat: int
    cool: int


# One entry per day, in DAYS order.
Week = tuple[tuple[Period, ...], ...]


@dataclass(frozen=True)
class Range:
    low: int
    high: int

    def __contains__(self, value: int) -> bool:
        return self.low <= value <= self.high

    def __and__(self, other: Range) -> Range:
        return Range(max(self.low, other.low), min(self.high, other.high))

    def __str__(self) -> str:
        return f"{self.low}-{self.high}"


@dataclass(frozen=True)
class Limits:
    heat: Range
    cool: Range
    min_gap: int
    max_periods: int
    name_len: int

    def within(self, heat: Range, cool: Range) -> Limits:
        """These device limits narrowed to the owner's envelope."""
        return Limits(
            self.heat & heat, self.cool & cool, self.min_gap, self.max_periods, self.name_len
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "heat": [self.heat.low, self.heat.high],
            "cool": [self.cool.low, self.cool.high],
            "min_gap": self.min_gap,
            "max_periods": self.max_periods,
            "name_len": self.name_len,
        }


@dataclass(frozen=True)
class Decoded:
    scale: str
    week: Week
    # Why the zone can't be written back, or None when the codec knows every key.
    unknown: str | None


# --- wire codec -------------------------------------------------------------


def decode(options: Any) -> Decoded:
    """Wire `{temperature_scale, days}` to a Week. Raises ScheduleFormatError."""
    if not isinstance(options, dict):
        raise ScheduleFormatError("schedule options are not an object")
    unknown: list[str] = []
    _note_unknown(options, _OPTION_KEYS, "options", unknown)
    scale = options.get("temperature_scale")
    if scale != "f":
        raise ScheduleFormatError(f"temperature scale {str(scale)[:10]!r} is unsupported")
    days = options.get("days")
    if not isinstance(days, list) or [
        d.get("name") if isinstance(d, dict) else None for d in days
    ] != list(DAYS):
        raise ScheduleFormatError("schedule days are not SUN..SAT")
    week = []
    for day in days:
        _note_unknown(day, _DAY_KEYS, day["name"], unknown)
        periods = day.get("periods")
        if not isinstance(periods, list):
            raise ScheduleFormatError(f"{day['name']} has no period list")
        week.append(tuple(_decode_period(day["name"], p, unknown) for p in periods))
    return Decoded(scale, tuple(week), "; ".join(unknown) or None)


def _decode_period(day: str, raw: Any, unknown: list[str]) -> Period:
    if not isinstance(raw, dict) or not isinstance(raw.get("value"), dict):
        raise ScheduleFormatError(f"{day} has a malformed period")
    _note_unknown(raw, _PERIOD_KEYS, f"{day} period", unknown)
    _note_unknown(raw["value"], _VALUE_KEYS, f"{day} period value", unknown)
    name, time, heat, cool = (
        raw.get("name"),
        raw.get("time"),
        raw["value"].get("heat"),
        raw["value"].get("cool"),
    )
    if not isinstance(name, str) or not all(_is_int(v) for v in (time, heat, cool)):
        raise ScheduleFormatError(f"{day} has a period with a missing or non-integer field")
    return Period(name, time, heat, cool)


def _note_unknown(obj: dict, known: set[str], where: str, unknown: list[str]) -> None:
    extra = sorted(set(obj) - known)
    if extra:
        unknown.append(f"unknown key {extra[0][:40]!r} in {where}")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def encode(week: Week, scale: str = "f") -> dict[str, Any]:
    """A Week to the wire object posted to `set_active_schedule`."""
    return {
        "temperature_scale": scale,
        "days": [
            {
                "name": day,
                "periods": [
                    {"name": p.name, "time": p.start, "value": {"cool": p.cool, "heat": p.heat}}
                    for p in periods
                ],
            }
            for day, periods in zip(DAYS, week, strict=True)
        ],
    }


def version(wire: Any) -> str:
    """`sha256:` and the hex digest of the canonical JSON of a wire schedule."""
    canonical = json.dumps(wire, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


# --- agent shape ------------------------------------------------------------


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def to_groups(week: Week) -> list[dict[str, Any]]:
    """Merge identical days into groups, ordered by each group's first day."""
    groups: dict[tuple[Period, ...], list[str]] = {}
    for day, periods in zip(DAYS, week, strict=True):
        groups.setdefault(periods, []).append(day)
    return [
        {
            "days": days,
            "periods": [
                {"name": p.name, "start": hhmm(p.start), "heat": p.heat, "cool": p.cool}
                for p in periods
            ],
        }
        for periods, days in groups.items()
    ]


@dataclass(frozen=True)
class PeriodInput:
    name: str
    start: str
    heat: int
    cool: int


@dataclass(frozen=True)
class GroupInput:
    days: Sequence[str]
    periods: Sequence[PeriodInput]


def validate(groups: Sequence[GroupInput], limits: Limits) -> tuple[Week | None, list[str]]:
    """Build a Week from agent groups, listing every error. The Week is None on any error."""
    errors: list[str] = []
    by_day: dict[str, tuple[Period, ...]] = {}
    for group in groups:
        periods = _periods(group, limits, errors)
        for day in group.days:
            if day not in DAYS:
                errors.append(f"unknown day {str(day)[:10]!r}; use {', '.join(DAYS)}")
            elif day in by_day:
                errors.append(f"{day} appears more than once")
            else:
                by_day[day] = periods
    missing = [day for day in DAYS if day not in by_day]
    if missing:
        errors.append(f"missing days: {', '.join(missing)}")
    if errors:
        return None, errors
    return tuple(by_day[day] for day in DAYS), []


def _periods(group: GroupInput, limits: Limits, errors: list[str]) -> tuple[Period, ...]:
    label = "/".join(str(d)[:3] for d in group.days) or "group"
    count = len(group.periods)
    if not 1 <= count <= limits.max_periods:
        errors.append(f"{label}: {count} periods; allowed 1 to {limits.max_periods}")
    periods = []
    previous: int | None = None
    for index, raw in enumerate(group.periods, 1):
        where = f"{label} period {index} ({str(raw.name)[:20]})"
        start = _start(raw.start, where, errors)
        if start is not None:
            if previous is not None and start <= previous:
                errors.append(f"{where}: starts at {raw.start}, not after the previous period")
            previous = start
        _check_period(raw, where, limits, errors)
        periods.append(Period(raw.name, start or 0, raw.heat, raw.cool))
    return tuple(periods)


def _start(raw: str, where: str, errors: list[str]) -> int | None:
    match = _START.match(str(raw))
    if not match:
        errors.append(f"{where}: start {str(raw)[:10]!r} is not HH:MM")
        return None
    minutes = int(match[1]) * 60 + int(match[2])
    if minutes % GRID_MINUTES:
        errors.append(f"{where}: start {raw} is not on the {GRID_MINUTES}-minute grid")
    return minutes


def _check_period(raw: PeriodInput, where: str, limits: Limits, errors: list[str]) -> None:
    name = raw.name
    if not (1 <= len(name) <= limits.name_len and name.isascii() and name.isprintable()):
        errors.append(f"{where}: name must be 1 to {limits.name_len} printable ASCII characters")
    for kind, value, allowed in (("heat", raw.heat, limits.heat), ("cool", raw.cool, limits.cool)):
        if not _is_int(value):
            errors.append(f"{where}: {kind} {value!r} is not a whole number")
        elif value not in allowed:
            errors.append(f"{where}: {kind} {value} is outside {allowed}")
    if _is_int(raw.heat) and _is_int(raw.cool) and raw.cool - raw.heat < limits.min_gap:
        errors.append(f"{where}: cool must be at least {limits.min_gap} above heat")


# --- diff -------------------------------------------------------------------


def diff(old: Week, new: Week) -> list[str]:
    """Human-readable changes, with days that changed the same way merged."""
    merged: dict[tuple[str, ...], list[str]] = {}
    for day, before, after in zip(DAYS, old, new, strict=True):
        changes = tuple(_day_changes(before, after))
        if changes:
            merged.setdefault(changes, []).append(day)
    return [f"{','.join(days)}: {change}" for changes, days in merged.items() for change in changes]


def _day_changes(before: tuple[Period, ...], after: tuple[Period, ...]):
    if before == after:
        return
    old = {p.name: p for p in before}
    if len(old) < len(before) or len({p.name for p in after}) < len(after):
        # Repeated names can't be matched up; show the whole day.
        yield f"{_describe_day(before)} -> {_describe_day(after)}"
        return
    new = {p.name: p for p in after}
    for p in before:
        if p.name not in new:
            yield f"remove {_describe(p)}"
    for p in after:
        was = old.get(p.name)
        if was is None:
            yield f"add {_describe(p)}"
        elif was != p:
            yield f"{p.name} {_describe_values(was)} -> {_describe_values(p)}"


def _describe_day(periods: tuple[Period, ...]) -> str:
    return ", ".join(_describe(p) for p in periods) or "(none)"


def _describe(p: Period) -> str:
    return f"{p.name} {_describe_values(p)}"


def _describe_values(p: Period) -> str:
    return f"{hhmm(p.start)} {p.heat}/{p.cool}"
