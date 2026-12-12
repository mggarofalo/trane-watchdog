import copy
import json

import pytest

from tests.conftest import FIXTURES
from trane_watchdog.schedule import (
    DAYS,
    GroupInput,
    Limits,
    Period,
    PeriodInput,
    Range,
    ScheduleFormatError,
    decode,
    diff,
    encode,
    to_groups,
    validate,
    version,
)

# Device limits from the zone JSON, narrowed to the default envelope.
DEVICE = Limits(Range(55, 90), Range(60, 99), min_gap=3, max_periods=4, name_len=10)
DEFAULT = DEVICE.within(Range(60, 74), Range(72, 85))


def basement_options():
    """The Basement schedule as read live on 2026-12-12: the only verified sample."""
    return json.loads((FIXTURES / "schedule.json").read_text())["options"]


def groups_of(week):
    return [
        GroupInput(g["days"], [PeriodInput(**p) for p in g["periods"]]) for g in to_groups(week)
    ]


def test_round_trip_is_byte_identical():
    options = basement_options()
    decoded = decode(options)
    assert decoded.unknown is None
    assert json.dumps(encode(decoded.week, decoded.scale)) == json.dumps(options)


def test_uniform_week_merges_into_one_group():
    groups = to_groups(decode(basement_options()).week)
    assert groups == [
        {
            "days": list(DAYS),
            "periods": [
                {"name": "Home", "start": "06:00", "heat": 70, "cool": 78},
                {"name": "Away", "start": "08:00", "heat": 62, "cool": 85},
                {"name": "Evening", "start": "18:00", "heat": 70, "cool": 78},
                {"name": "Sleep", "start": "22:00", "heat": 62, "cool": 82},
            ],
        }
    ]


def test_differing_days_split_into_groups():
    options = basement_options()
    options["days"][6]["periods"][0]["value"]["heat"] = 68  # SAT
    groups = to_groups(decode(options).week)
    assert [g["days"] for g in groups] == [["SUN", "MON", "TUE", "WED", "THU", "FRI"], ["SAT"]]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda o: o.update(extra=1),
        lambda o: o["days"][2].update(flag=True),
        lambda o: o["days"][3]["periods"][1].update(fan="auto"),
        lambda o: o["days"][0]["periods"][0]["value"].update(humidity=40),
    ],
)
def test_unknown_wire_key_makes_zone_unwritable(mutate):
    options = basement_options()
    mutate(options)
    decoded = decode(options)
    assert decoded.unknown is not None
    assert "unknown key" in decoded.unknown


@pytest.mark.parametrize(
    "mutate",
    [
        lambda o: o.update(temperature_scale="c"),
        lambda o: o["days"].pop(),
        lambda o: o["days"].reverse(),
        lambda o: o["days"][0]["periods"][0].update(time="06:00"),
        lambda o: o["days"][0]["periods"][0]["value"].pop("heat"),
    ],
)
def test_malformed_wire_raises(mutate):
    options = basement_options()
    mutate(options)
    with pytest.raises(ScheduleFormatError):
        decode(options)


def test_version_is_canonical_and_sensitive():
    options = basement_options()
    shuffled = json.loads(json.dumps(options, sort_keys=True))
    assert version(options) == version(shuffled)
    assert version(options).startswith("sha256:") and len(version(options)) == 71
    changed = copy.deepcopy(options)
    changed["days"][1]["periods"][1]["value"]["heat"] = 63
    assert version(changed) != version(options)


def test_basement_schedule_passes_the_default_envelope():
    week = decode(basement_options()).week
    built, errors = validate(groups_of(week), DEFAULT)
    assert errors == []
    assert built == week


def test_every_error_is_listed():
    week = decode(basement_options()).week
    groups = groups_of(week)
    weekday = GroupInput(
        ["MON"],
        [
            PeriodInput("Home", "06:00", 70, 78),
            PeriodInput("Away", "07:10", 62, 85),
            PeriodInput("Evening", "18:00", 72, 74),
        ],
    )
    rest = GroupInput([d for d in DAYS if d != "MON"], groups[0].periods)
    _, errors = validate([weekday, rest], DEFAULT)
    assert len(errors) == 2
    assert any("07:10" in e and "15-minute grid" in e for e in errors)
    assert any("at least 3 above heat" in e for e in errors)


def test_envelope_rejects_76_heat():
    groups = groups_of(decode(basement_options()).week)
    hot = GroupInput(groups[0].days, [PeriodInput("Home", "06:00", 76, 80)])
    built, errors = validate([hot], DEFAULT)
    assert built is None
    assert errors == ["SUN/MON/TUE/WED/THU/FRI/SAT period 1 (Home): heat 76 is outside 60-74"]


@pytest.mark.parametrize(
    ("groups", "fragment"),
    [
        ([GroupInput(DAYS[:6], [PeriodInput("A", "06:00", 70, 78)])], "missing days: SAT"),
        (
            [
                GroupInput(DAYS, [PeriodInput("A", "06:00", 70, 78)]),
                GroupInput(["SUN"], [PeriodInput("A", "06:00", 70, 78)]),
            ],
            "SUN appears more than once",
        ),
        ([GroupInput([*DAYS, "FUN"], [PeriodInput("A", "06:00", 70, 78)])], "unknown day"),
        ([GroupInput(DAYS, [])], "0 periods"),
        (
            [GroupInput(DAYS, [PeriodInput(str(i), f"0{i}:00", 70, 78) for i in range(5)])],
            "5 periods",
        ),
        (
            [
                GroupInput(
                    DAYS, [PeriodInput("A", "08:00", 70, 78), PeriodInput("B", "06:00", 70, 78)]
                )
            ],
            "not after the previous",
        ),
        ([GroupInput(DAYS, [PeriodInput("A", "6:00", 70, 78)])], "is not HH:MM"),
        ([GroupInput(DAYS, [PeriodInput("A", "24:00", 70, 78)])], "is not HH:MM"),
        ([GroupInput(DAYS, [PeriodInput("Elevenchars", "06:00", 70, 78)])], "1 to 10 printable"),
        ([GroupInput(DAYS, [PeriodInput("", "06:00", 70, 78)])], "1 to 10 printable"),
        ([GroupInput(DAYS, [PeriodInput("Café", "06:00", 70, 78)])], "printable ASCII"),
        ([GroupInput(DAYS, [PeriodInput("A", "06:00", 70.5, 78)])], "not a whole number"),
        ([GroupInput(DAYS, [PeriodInput("A", "06:00", 70, 90)])], "cool 90 is outside 72-85"),
    ],
)
def test_validation_errors(groups, fragment):
    built, errors = validate(groups, DEFAULT)
    assert built is None
    assert any(fragment in e for e in errors), errors


def test_device_limits_narrow_the_envelope():
    device = Limits(Range(55, 72), Range(74, 99), 3, 4, 10)
    assert device.within(Range(60, 74), Range(72, 85)) == Limits(
        Range(60, 72), Range(74, 85), 3, 4, 10
    )


def test_diff_merges_days_changed_alike():
    week = decode(basement_options()).week
    new = list(week)
    for i in (1, 2, 3, 4, 5):
        periods = list(new[i])
        periods[1] = Period("Away", 480, 63, 85)
        new[i] = tuple(periods)
    new[6] = (*new[6][:3],)  # SAT: drop Sleep
    assert diff(week, tuple(new)) == [
        "MON,TUE,WED,THU,FRI: Away 08:00 62/85 -> 08:00 63/85",
        "SAT: remove Sleep 22:00 62/82",
    ]
    assert diff(week, week) == []


def test_diff_with_repeated_names_shows_whole_day():
    week = decode(basement_options()).week
    new = list(week)
    new[0] = (Period("A", 360, 70, 78), Period("A", 480, 62, 85))
    [line] = diff(week, tuple(new))
    assert line.startswith("SUN: Home 06:00 70/78") and "-> A 06:00 70/78, A 08:00 62/85" in line
