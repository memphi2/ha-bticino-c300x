"""Native summaries stay bounded, read-only and truthful about missing data."""

import json
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x.dashboard import _dashboard_item_for_entity
from custom_components.bticino_c300x.dashboard_details import entity_details


def snapshot(value="on", **attrs):
    return SimpleNamespace(state=value, attributes=attrs)


@pytest.mark.parametrize("value", [None, "unknown", True, float("nan"), float("inf"), -1, 101])
def test_missing_or_invalid_cover_position_is_never_shown_closed(value):
    details = entity_details("cover.room", snapshot("opening", current_position=value), "Opening", "C")
    assert details["position"] is None
    assert details["value"] == "?"
    assert details["activity"] == "opening"
    json.dumps(details, allow_nan=False)


@pytest.mark.parametrize("value", [0, 25, 100])
def test_read_only_cover_position_does_not_require_set_position_feature(value):
    details = entity_details("cover.room", snapshot("open", current_position=value), "Open", "C")
    assert details["position"] == value
    assert details["value"] == str(value)


@pytest.mark.parametrize("value", [None, "unknown", "unavailable"])
def test_unavailable_details_do_not_leak_old_values(value):
    state = snapshot(value, current_temperature=23, battery_level=60) if value else None
    details = entity_details("climate.room", state, "Offline", "C")
    assert details["value"] == "Offline"
    assert details["fields"] == []


@pytest.mark.parametrize("action,expected", [("idle", "idle"), ("heating", "heating"),
    ("cooling", "cooling"), (None, "unknown"), ([], "unknown"), ("invalid", "unknown")])
def test_climate_activity_is_not_inferred_from_operating_mode(action, expected):
    details = entity_details("climate.room", snapshot("heat", current_temperature=20.5, hvac_action=action), "Heat", "C")
    assert details["value"] == "20.5"
    assert details["activity"] == expected
    assert details["state_label"] == "Heat"


def test_sensor_precision_units_and_attribute_allowlist():
    state = snapshot("1234567.25", unit_of_measurement="kWh", suggested_display_precision=2,
                     battery_level=75, humidity=41.5, illuminance=300,
                     access_token="private", arbitrary={"secret": "private"})
    details = entity_details("sensor.meter", state, "1234567.25 kWh", "C")
    assert details["value"] == "1234567.25"
    assert details["unit"] == "kWh"
    assert details["fields"] == [
        {"label": "battery_level", "value": "75", "unit": "%"},
        {"label": "humidity", "value": "41.5", "unit": "%"},
        {"label": "illuminance", "value": "300", "unit": "lx"},
    ]
    assert "private" not in json.dumps(details)
    assert len(json.dumps(details)) < 800
    state.attributes.pop("suggested_display_precision")
    assert entity_details("sensor.meter", state, "Value", "C")["value"] == "1234567.25"


def test_sensor_rejects_invalid_secondary_values_and_duplicate_main_reading():
    details = entity_details("sensor.humidity", snapshot("40", device_class="humidity", humidity=40,
                             battery_level=101, illuminance=-1), "40 %", "C")
    assert details["fields"] == []


@pytest.mark.parametrize("precision", [None, True, -1, 7, "2"])
def test_invalid_precision_preserves_reported_value(precision):
    details = entity_details("sensor.meter", snapshot("1234567.25", suggested_display_precision=precision), "Value", "C")
    assert details["value"] == "1234567.25"


def test_extreme_sensor_value_is_not_truncated_to_a_different_number():
    details = entity_details("sensor.meter", snapshot("1e100", suggested_display_precision=2), "Value", "C")
    assert float(details["value"]) == 1e100
    assert len(details["value"]) < 60


@pytest.mark.parametrize("entity,value,attrs,expected,unit", [
    ("light.room", "on", {"brightness": 128}, "50", "%"),
    ("light.room", "off", {"brightness": 128}, "Off", ""),
    ("light.room", "on", {"brightness": -1}, "On", ""),
    ("fan.room", "on", {"percentage": 66}, "66", "%"),
    ("fan.room", "off", {"percentage": 66}, "Off", ""),
])
def test_light_and_fan_summaries_preserve_off_and_unknown_levels(entity, value, attrs, expected, unit):
    details = entity_details(entity, snapshot(value, **attrs), value.title(), "C")
    assert (details["value"], details["unit"]) == (expected, unit)


def test_payload_includes_fan_controls_and_read_only_sensor_details():
    states = {
        "fan.room": snapshot(supported_features=63, percentage=50, preset_modes=["sleep"]),
        "binary_sensor.door": snapshot(device_class="door", battery_level=80),
    }
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))
    fan = _dashboard_item_for_entity(hass, "fan.room", 0)
    assert len(fan["controls"]) == 5
    assert fan["details"]["value"] == "50"
    door = _dashboard_item_for_entity(hass, "binary_sensor.door", 1, language="de")
    assert "controls" not in door
    assert door["details"]["value"] == "Offen"
    assert door["color"] == "#ff6b6b"


@pytest.mark.parametrize(
    ("value", "device_class", "expected"),
    [
        # A timestamp is shown as local day, month and time, never as ISO text.
        ("2026-11-14T09:30:00+00:00", "timestamp", "14.11. 09:30"),
        ("2026-11-14T09:30:00Z", "timestamp", "14.11. 09:30"),
        ("2026-11-14", "date", "14.11.2026"),
        # What does not parse keeps the plain label.
        ("soon", "timestamp", "soon"),
        ("2026-11-14T09:30:00+00:00", None, "2026-11-14T09:30:00+00:00"),
    ],
)
def test_timestamp_and_date_sensors_show_a_short_local_time(value, device_class, expected):
    from homeassistant.util import dt as dt_util

    dt_util.set_default_time_zone(dt_util.UTC)
    attrs = {"device_class": device_class} if device_class else {}
    item = _dashboard_item_for_entity(
        SimpleNamespace(
            states=SimpleNamespace(get=lambda _entity: snapshot(value, **attrs)),
            config=SimpleNamespace(language="en"),
        ),
        "sensor.last_ring",
        10,
    )
    assert item["state_label"] == expected
    assert item["details"]["value"] == expected


def test_a_timestamp_shows_in_the_local_time_zone():
    from zoneinfo import ZoneInfo

    from homeassistant.util import dt as dt_util

    dt_util.set_default_time_zone(ZoneInfo("Europe/Berlin"))
    try:
        item = _dashboard_item_for_entity(
            SimpleNamespace(
                states=SimpleNamespace(
                    get=lambda _entity: snapshot("2026-11-14T09:30:00+00:00", device_class="timestamp")
                ),
                config=SimpleNamespace(language="de"),
            ),
            "sensor.last_ring",
            10,
        )
    finally:
        dt_util.set_default_time_zone(dt_util.UTC)
    assert item["state_label"] == "14.11. 10:30"


def test_a_text_that_is_cut_to_fit_ends_in_three_dots():
    from custom_components.bticino_c300x.dashboard import _dashboard_text

    assert _dashboard_text("short", "x", 60) == "short"
    assert _dashboard_text("a" * 60, "x", 60) == "a" * 60
    cut = _dashboard_text("word " * 30, "x", 20)
    assert cut == "word word word wo..."
    assert len(cut) == 20
    assert _dashboard_text("  spaced \n out  ", "x", 60) == "spaced out"
    assert _dashboard_text("", "fallback", 60) == "fallback"
    assert _dashboard_text(None, "z" * 100, 60) == "z" * 60
    # A long sensor text reaches the tile marked as cut.
    item = _dashboard_item_for_entity(
        SimpleNamespace(
            states=SimpleNamespace(get=lambda _entity: snapshot("w" * 90)),
            config=SimpleNamespace(language="en"),
        ),
        "sensor.note",
        10,
    )
    assert item["state_label"] == "w" * 57 + "..."


@pytest.mark.parametrize(
    ("attrs", "expected"),
    [
        ({"media_title": "Song", "media_artist": "Band"}, "Band - Song"),
        ({"media_title": "Song"}, "Song"),
        ({"media_artist": "Band"}, "Band"),
        ({"media_title": "S" * 80, "media_artist": "B" * 60}, ("B" * 37 + "..." + " - " + "S" * 17)),
        ({"media_title": 5, "media_artist": None}, "Playing"),
        ({}, "Playing"),
    ],
)
def test_a_media_player_reads_artist_and_title(attrs, expected):
    details = entity_details("media_player.room", snapshot("playing", **attrs), "Playing", "C")

    assert details["value"][:60] == details["value"]
    assert len(details["value"]) <= 60
    if "S" * 80 in attrs.values():
        assert details["value"].startswith("B" * 37 + "...")
    else:
        assert details["value"] == expected


def test_what_is_playing_is_only_read_while_it_plays():
    details = entity_details(
        "media_player.room", snapshot("off", media_title="Song", media_artist="Band"), "Off", "C"
    )
    assert details["value"] == "Off"


@pytest.mark.parametrize(
    ("entity_id", "kind"),
    [("automation.night", "switch"), ("siren.hall", "switch"), ("person.example", "entity"), ("device_tracker.phone", "entity")],
)
def test_automations_sirens_and_presence_are_tiles(entity_id, kind):
    item = _dashboard_item_for_entity(
        SimpleNamespace(
            states=SimpleNamespace(get=lambda _entity: snapshot("on")),
            config=SimpleNamespace(language="en"),
        ),
        entity_id,
        10,
    )
    assert item is not None
    assert item["_kind"] == kind


@pytest.mark.parametrize(
    ("language", "home", "away"),
    [("en", "Home", "Away"), ("de", "Zuhause", "Unterwegs"), ("fr", "Maison", "Absent"), ("it", "Casa", "Fuori")],
)
def test_a_person_reads_home_away_or_the_zone(language, home, away):
    def label(value):
        return _dashboard_item_for_entity(
            SimpleNamespace(
                states=SimpleNamespace(get=lambda _entity: snapshot(value)),
                config=SimpleNamespace(language=language),
            ),
            "person.example",
            10,
            language=language,
        )

    assert label("home")["state_label"] == home
    assert label("not_home")["state_label"] == away
    # A zone has its own name, which is the label.
    assert label("Work")["state_label"] == "Work"
    # At home is good news, away is neither.
    assert label("home")["color"] == "#58d68d"
    assert "color" not in label("not_home") or label("not_home")["color"] != "#58d68d"
