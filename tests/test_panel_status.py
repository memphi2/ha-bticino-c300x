"""State summaries for the panel in both supported languages."""

from datetime import UTC, datetime

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x.panel_details import accent, details
from custom_components.bticino_c300x.panel_status import ACTIVITY
from custom_components.bticino_c300x.smart_home import tile

WHEN = datetime(2026, 1, 1, 20, 45, tzinfo=UTC)
STAMP = dt.as_local(WHEN).strftime("%d.%m. %H:%M")


def labels(state, de=False):
    row = tile(0, state.entity_id, state, de=de).decode().rstrip().split("\t")
    assert len(row) == 15
    return row[4], row[6], row[7]


@pytest.mark.parametrize("domain", ["button", "input_button", "scene"])
def test_restored_action_shows_time_of_use(domain):
    state = State(
        f"{domain}.example",
        WHEN.isoformat(),
        last_changed=WHEN.replace(hour=22),
    )
    assert labels(state, True)[2] == "Zuletzt " + STAMP


@pytest.mark.parametrize("kind", list(BinarySensorDeviceClass))
def test_binary_labels(kind):
    states = [
        State("binary_sensor.demo", raw, {"device_class": kind})
        for raw in ("on", "off")
    ]
    for de in (False, True):
        on, off = (labels(state, de)[1] for state in states)
        assert on != off and {on, off}.isdisjoint({"On", "Off", "An", "Aus"})


@pytest.mark.parametrize("domain", sorted(ACTIVITY))
def test_last_activity(domain):
    key = f"{domain}.example"
    assert labels(State(key, WHEN.isoformat()))[:2] == (STAMP, STAMP)
    assert labels(State(key, "unknown"), True)[2] == "-"
    assert labels(State(key, "unavailable"), True)[0] == "Nicht verfügbar"


@pytest.mark.parametrize(
    ("kind", "en", "de"),
    [("executed", "Executed", "Ausgeführt"), ("missed", "Missed", "Verpasst")],
)
def test_event_outcome_labels(kind, en, de):
    state = State("event.example", WHEN.isoformat(), {"event_type": kind})
    assert labels(state)[1] == en
    assert labels(state, True)[1] == de


def test_action_event_with_inferred_source():
    event = State(
        "event.example",
        WHEN.isoformat(),
        {
            "event_type": "door_unlock",
            "source": "app",
            "attribution": "inferred",
            "target_name": "Gate",
        },
    )
    assert labels(event) == ("Unlock requested", "Unlock requested", "App? / Gate")
    assert labels(event, True)[1] == "Türöffnung angefragt"
    assert labels(State("event.example", "unknown"), True)[1] == "Kein Ereignis"


@pytest.mark.parametrize(
    ("domain", "raw", "attrs", "expected"),
    [
        ("counter", "42", {"step": 3}, "Schritt 3"),
        ("group", "on", {"entity_id": ["switch.a", "switch.b"]}, "Entitäten 2"),
        ("automation", "on", {"last_triggered": WHEN.isoformat()}, "Zuletzt " + STAMP),
        ("script", "off", {"last_triggered": WHEN}, "Zuletzt " + STAMP),
        ("schedule", "off", {"next_event": WHEN}, "Wechsel " + STAMP),
        ("air_quality", "10", {"air_quality_index": 0}, "AQI 0"),
        ("todo", "0", {}, "Offene Aufgaben"),
        ("timer_list", "2", {}, "Aktive Timer"),
    ],
)
def test_extra_information(domain, raw, attrs, expected):
    state = State(f"{domain}.example", raw, attrs)
    assert labels(state, True)[2] == expected
    assert details(state)[6] == raw


def test_a_timer_list_shows_a_clock_and_its_running_timers():
    """Its state is the number of running timers; it has no attributes for them."""
    running, idle = (State("timer_list.kitchen", raw, {"supported_features": 63}) for raw in ("2", "0"))
    assert details(running)[:3] == ("clock", "2", "Active timers")
    assert details(idle)[:3] == ("clock", "0", "Active timers")
    assert accent(running) == accent(State("timer.kitchen", "active")) != accent(idle)


@pytest.mark.parametrize(("de", "caption"), [(True, "Aktive Timer"), (False, "Active timers")])
def test_timer_list_only_labels_counts_as_active_timers(de, caption):
    for count in ("0", "2"):
        assert labels(State("timer_list.kitchen", count), de) == (count, count, caption)
    assert labels(State("timer_list.kitchen", "paused"), de)[2] != caption


@pytest.mark.parametrize(
    "stamp", ["2026-02-31T12:00:00+00:00", "9999-12-31T23:59:59-14:00"]
)
def test_impossible_dates_leave_the_tile_intact(stamp):
    """A date Python cannot represent locally must not end the panel update."""
    for state in (
        State("automation.example", "on", {"last_triggered": stamp}),
        State("schedule.example", "off", {"next_event": stamp}),
        State("tts.example", stamp),
    ):
        assert STAMP not in labels(state, True)[2]
