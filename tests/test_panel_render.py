"""Texts a tile shows from a state's attributes and change times."""

from datetime import UTC, datetime

from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x.panel_render import attribute, time_text


def test_a_change_time_shows_in_the_chosen_format(monkeypatch):
    monkeypatch.setattr(dt, "DEFAULT_TIME_ZONE", UTC)
    changed = datetime(2026, 12, 22, 7, 5, tzinfo=UTC)
    assert time_text(changed, "date") == "2026-12-22"
    assert time_text(changed, "time") == "07:05"
    assert time_text(changed, "datetime") == "2026-12-22 07:05"


def test_a_domain_attribute_is_shown_only_for_its_domain():
    # An imported tile may name a weather reading on a sensor.
    sensor = State("sensor.garage", "21", {"pressure": 1013})
    assert attribute(sensor, "pressure", False, None) is None


def test_timer_and_schedule_times_show_as_local_time(monkeypatch):
    monkeypatch.setattr(dt, "DEFAULT_TIME_ZONE", UTC)
    timer = State("timer.tea", "active", {"finishes_at": "2026-12-22T07:05:00+00:00"})
    schedule = State("schedule.heating", "off", {"next_event": datetime(2026, 12, 23, 6, 30, tzinfo=UTC)})
    assert attribute(timer, "finishes_at", True, None) == "22.12. 07:05"
    assert attribute(schedule, "next_event", True, None) == "23.12. 06:30"


def test_a_switch_attribute_shows_on_or_off():
    player = State("media_player.flur", "playing", {"shuffle": True})
    fan = State("fan.werkstatt", "on", {"oscillating": False})
    assert attribute(player, "shuffle", True, None) == "Ein"
    assert attribute(fan, "oscillating", False, None) == "Off"


def test_a_mode_uses_the_translated_label_of_its_integration():
    climate = State("climate.flur", "heat", {"preset_mode": "eco"})

    def lookup(value, key=None):
        return "Sparbetrieb" if (value, key) == ("eco", "preset_mode") else None

    assert attribute(climate, "preset_mode", True, lookup) == "Sparbetrieb"
    assert attribute(climate, "preset_mode", True, None) == "eco"
