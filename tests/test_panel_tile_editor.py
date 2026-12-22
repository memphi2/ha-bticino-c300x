"""Form controls for tile geometry and entity-specific actions."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x import panel_tiles as tiles
from custom_components.bticino_c300x.smart_home import PAGES

DOMAINS = PAGES["favorites"]


def form(row):
    return tiles.validate([row], DOMAINS)


@pytest.mark.parametrize("gesture", tiles.GESTURES)
@pytest.mark.parametrize("domain", ["button", "input_button", "scene", "script"])
def test_direct_action_from_menu_and_dashboard(domain, gesture):
    entity = f"{domain}.example"
    service = "press" if "button" in domain else "turn_on"
    source = {
        "entity": entity,
        gesture: {
            "action": "perform-action",
            "perform_action": f"{domain}.{service}",
            "target": {"entity_id": entity},
        },
    }
    row = tiles.editable(source)
    assert row == {"entity": entity, gesture: "direct"}
    options = {tiles.TILES: form(row)}
    hass = SimpleNamespace(
        states={entity: State(entity, "on")},
        services=SimpleNamespace(async_call=AsyncMock()),
    )
    asyncio.run(
        tiles.activate(hass, options, entity, f"gesture{tiles.GESTURES.index(gesture)}")
    )
    hass.services.async_call.assert_awaited_once_with(
        domain, service, {"entity_id": entity}, blocking=True
    )


@pytest.mark.parametrize(
    "entity",
    ["light.demo", "script.all", "scene.all", "lock.entry", "alarm_control_panel.home"],
)
def test_direct_action_restricted(entity):
    with pytest.raises(ValueError):
        form({"entity": entity, "tap_action": "direct"})


@pytest.mark.parametrize(
    ("rows", "size"), [(1, "compact"), (2, "medium"), (3, "fill"), ("auto", "fill")]
)
@pytest.mark.parametrize("columns", [1, 6, 12, "full"])
def test_grid_options_become_editable_controls(rows, size, columns):
    entity = "sensor.example"
    row = tiles.editable(
        {"entity": entity, "grid_options": {"columns": columns, "rows": rows}}
    )
    width = 12 if columns == "full" else columns
    assert row == {"entity": entity, "width": width, "size": size}
    style = tiles.settings({tiles.TILES: form(row)})[entity]
    assert style["_columns"] == width and style["size"] == size


@pytest.mark.parametrize("width", [True, 0, 13, 1.5, "6", None])
def test_bad_width(width):
    with pytest.raises(ValueError):
        tiles.validate([{"entity": "sensor.demo", "width": width}], DOMAINS)


def test_source_press_rechecks_visible_choices():
    from custom_components.bticino_c300x.panel_session import PanelSession
    from custom_components.bticino_c300x.smart_home import tile

    entity = "media_player.room"

    def player(inputs):
        return State(
            entity, "playing", {"supported_features": 2048, "source_list": inputs}
        )

    item = {"entity": entity, "features": "media-player-source"}
    options = {tiles.TILES: form(item)}
    state = player(["Radio", "TV", "Other", "DVD"])
    data = tile(120, entity, state, style=item).decode().strip().split("\t")
    assert data[-1] == "+" and data[-3][11:] == "Radio"
    command = "120 !" + data[-3][1:11]
    call = AsyncMock()
    session = PanelSession(
        hass=SimpleNamespace(
            states={entity: state}, services=SimpleNamespace(async_call=call)
        ),
        entry=SimpleNamespace(options=options, runtime_data=SimpleNamespace(feed=None)),
    )

    async def run():
        for sources in (["TV", "DVD"], ["TV", "DVD", "Other", "Radio"]):
            session.hass.states[entity] = player(sources)
            await session._act({120: entity}, command, -1)
            call.assert_not_awaited()
        session.hass.states[entity] = player(["TV", "Radio"])
        await session._act({120: entity}, command, -1)
        call.assert_awaited_once_with(
            "media_player",
            "select_source",
            {"entity_id": entity, "source": "Radio"},
            blocking=True,
        )

    asyncio.run(run())


@pytest.mark.parametrize(
    ("entity", "feature", "opts"),
    [
        ("cover", "cover-tilt-favorite", {"presets": ["101"]}),
        ("timer", "timer-presets", {"presets": ["0"]}),
        ("timer", "timer-presets", {"presets": ["1", "01"]}),
        ("timer", "timer-presets", {"presets": ["1", "2", "3", "4"]}),
        ("sensor", "bar-gauge", {"min": 100, "max": 100}),
        ("light", "light-color-favorites", {"colors": ["red"]}),
        ("switch", "toggle", {"presets": ["25"]}),
    ],
)
def test_bad_feature_settings(entity, feature, opts):
    with pytest.raises(ValueError):
        form({"entity": entity + ".demo", "features": feature, **opts})


@pytest.mark.parametrize(
    ("domain", "feature", "attrs", "field", "value"),
    [
        (
            "climate",
            "target-humidity",
            {
                "supported_features": 4,
                "min_humidity": 20,
                "max_humidity": 80,
                "humidity": 50,
            },
            "humidity",
            35,
        ),
        (
            "media_player",
            "media-player-volume-slider",
            {"supported_features": 4, "volume_level": 0.5},
            "volume_level",
            0.25,
        ),
        (
            "light",
            "light-color-temp",
            {
                "supported_color_modes": ["color_temp"],
                "min_color_temp_kelvin": 2000,
                "max_color_temp_kelvin": 6000,
                "color_temp_kelvin": 3500,
            },
            "color_temp_kelvin",
            3000,
        ),
        (
            "cover",
            "cover-tilt-position",
            {"supported_features": 128, "current_tilt_position": 50},
            "tilt_position",
            25,
        ),
    ],
)
def test_range_uses_selected_control(domain, feature, attrs, field, value):
    entity = domain + ".demo"
    options = {tiles.TILES: form({"entity": entity, "features": feature})}
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: State(entity, "on", attrs)},
        services=SimpleNamespace(async_call=call),
    )
    asyncio.run(tiles.activate(hass, options, entity, "range 250"))
    assert call.await_args.args[2] == {"entity_id": entity, field: value}
    hass.states[entity] = State(entity, "on", {})
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, options, entity, "range 250"))
    call.assert_awaited_once()


@pytest.mark.parametrize(
    ("raw", "visible"),
    [
        ("5", False),
        ("5.1", True),
        ("10", False),
        ("nan", False),
        ("unknown", False),
        ("abc", False),
    ],
)
def test_numeric_tile_condition(raw, visible):
    entity = "sensor.demo"
    card = {
        "entity": entity,
        "visibility": [
            {"entity": entity, "condition": "numeric_state", "above": 5, "below": 10}
        ],
    }
    row = form(tiles.editable(card))[0]
    assert tiles.visible(row, State(entity, raw)) is visible
    assert not tiles.visible(row, None)
    assert not tiles.visible(row, State("input_text.demo", "6", {"mode": "password"}))


@pytest.mark.parametrize(
    "bounds", [{}, {"above": 10, "below": 10}, {"below": True}, {"above": "other"}]
)
def test_bad_numeric_bounds(bounds):
    with pytest.raises(ValueError):
        tiles.validate(
            [{"entity": "sensor.demo", "visibility": "numeric_state", **bounds}],
            DOMAINS,
        )


@pytest.mark.parametrize(
    ("domain", "feature", "attrs"),
    [
        ("calendar", "calendar-add", {}),
        ("todo", "todo-add", {"supported_features": 4}),
        ("input_datetime", "time-set", {"has_date": True}),
        ("input_datetime", "date-set", {"has_time": True}),
        ("input_text", "text-set", {"mode": "password"}),
    ],
)
def test_editor_hidden_when_unavailable(domain, feature, attrs):
    state = State(domain + ".demo", "on", attrs)
    assert not tiles.feature_row(
        {"entity": state.entity_id, "features": feature},
        state,
        lambda c: c.label,
        False,
    )


def test_confined_perform_action_and_tile_script():
    from custom_components.bticino_c300x import panel_scripts

    entity = "light.desk"
    row = {"tile": entity, "label": "Study", "script": "script.study"}
    action = {
        "action": "perform-action",
        "perform_action": "light.turn_on",
        "target": {"entity_id": entity},
    }
    assert not tiles.supported_gesture(
        entity, {**action, "target": {"entity_id": "light.other"}}
    )
    assert not tiles.supported_gesture(entity, {**action, "data": {"brightness": 1}})
    assert not tiles.supported_gesture(
        entity, {"action": "url", "url_path": "https://example.org"}
    )
    card = tiles.editable({"entity": entity, "tap_action": action})
    assert card["tap_action"] == "turn_on"
    card["hold_action"] = "script:" + panel_scripts.action_key(row)
    options = {tiles.TILES: tiles.validate([card], DOMAINS)}
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: State(entity, "off")}, services=SimpleNamespace(async_call=call)
    )
    asyncio.run(tiles.activate(hass, options, entity, "gesture0"))
    call.assert_awaited_once_with(
        "light", "turn_on", {"entity_id": entity}, blocking=True
    )
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, options, entity, "gesture1"))
    options[panel_scripts.SCRIPTS] = [row]
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, options, entity, "gesture1"))
    hass.states["script.study"] = State("script.study", "off")
    asyncio.run(tiles.activate(hass, options, entity, "gesture1"))
    call.assert_awaited_with(
        "script", "turn_on", {"entity_id": "script.study"}, blocking=True
    )


@pytest.mark.parametrize(
    ("entity", "action", "mask"),
    [
        ("cover.door", "stop_cover", 8),
        ("media_player.tv", "media_play", 16384),
        ("fan.hall", "turn_on", 32),
    ],
)
def test_gesture_rechecks_current_capabilities(entity, action, mask):
    options = {tiles.TILES: [{"entity": entity, "tap_action": action}]}
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: State(entity, "off", {"supported_features": mask})},
        services=SimpleNamespace(async_call=call),
    )
    asyncio.run(tiles.activate(hass, options, entity, "gesture0"))
    hass.states[entity] = State(entity, "off", {"supported_features": 0})
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, options, entity, "gesture0"))
    call.assert_awaited_once_with(
        entity.partition(".")[0], action, {"entity_id": entity}, blocking=True
    )


@pytest.mark.parametrize(
    ("action", "domain"),
    [
        (action, domain)
        for action, domains in tiles.CONTROL_SERVICES.items()
        for domain in sorted(domains)
    ],
)
def test_configured_gesture_for_current_entity_only(action, domain):
    entity = f"{domain}.example"
    raw = {
        "timer": "active",
        "vacuum": "cleaning",
        "lawn_mower": "mowing",
        "media_player": "playing",
    }.get(domain, "on")
    if action == "start" and domain == "timer":
        raw = "paused"
    state = State(entity, raw, {"supported_features": 65535, "percentage": 50})
    gesture = {
        "action": "perform-action",
        "target": {"entity_id": entity},
        "perform_action": f"{domain}.{action}",
    }
    assert tiles.supported_gesture(entity, gesture)
    item = tiles.editable({"entity": entity, "icon_hold_action": gesture})
    opts = {tiles.TILES: form(item)}
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: state}, services=SimpleNamespace(async_call=call)
    )
    asyncio.run(tiles.activate(hass, opts, entity, "gesture4"))
    call.assert_awaited_once_with(domain, action, {"entity_id": entity}, blocking=True)
    hass.states[entity] = State(
        entity,
        "unavailable" if domain in ("counter", "image_processing", "timer") else raw,
    )
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, opts, entity, "gesture4"))
    assert call.await_count == 1


def test_option_buttons_keep_current_mode_visible_and_reject_stale_tap():
    from custom_components.bticino_c300x.smart_home import tile

    entity = "input_select.room"
    item = {"entity": entity, "features": "select-buttons"}
    state = State(
        entity, "Night", {"options": ["Off", "Early", "Day", "Late", "Night"]}
    )
    row = tile(0, entity, state, style=item).decode().strip().split("\t")
    assert row[-1] == "+" and row[-2][0] == "S" and row[-2][11:] == "Night"
    updated = State(entity, "Day", dict(state.attributes))
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: updated}, services=SimpleNamespace(async_call=call)
    )
    with pytest.raises(ValueError):
        asyncio.run(
            tiles.activate(hass, {tiles.TILES: form(item)}, entity, "!" + row[-2][1:11])
        )
    call.assert_not_awaited()


def test_player_content_is_localized_and_domain_bound():
    from custom_components.bticino_c300x.smart_home import tile

    entity = "media_player.room"
    data = {
        "source": "Radio",
        "is_volume_muted": True,
        "volume_level": 0.42,
        "repeat": "one",
    }
    item = form({"entity": entity, "state_content": list(data)})[0]
    state = State(entity, "playing", data)
    for de, expected in (
        (True, "Radio / Stumm / 42% / Ein Titel"),
        (False, "Radio / Muted / 42% / One"),
    ):
        assert (
            tile(0, entity, state, style=item, de=de).decode().split("\t")[4]
            == expected
        )
    with pytest.raises(ValueError):
        form({**item, "entity": "sensor.room"})


@pytest.mark.parametrize(
    "domain,raw,attrs,feature,values,caption,service,data",
    [
        (
            "climate",
            "heat",
            {
                "supported_features": 1,
                "min_temp": 10,
                "max_temp": 26,
                "temperature": 20.5,
                "target_temp_step": 0.5,
            },
            "temperature-presets",
            ["20.25", "20.5", "28"],
            "20.5 C",
            "set_temperature",
            {"temperature": 20.5},
        ),
        (
            "light",
            "off",
            {"supported_color_modes": ["brightness"]},
            "light-brightness-presets",
            ["0"],
            "0%",
            "turn_off",
            {},
        ),
        (
            "fan",
            "on",
            {"supported_features": 1, "percentage": 33, "percentage_step": 100 / 3},
            "fan-speed-presets",
            ["1", "30", "33"],
            "33%",
            "set_percentage",
            {"percentage": 33},
        ),
        (
            "media_player",
            "playing",
            {"supported_features": 4, "volume_level": 0.35},
            "media-player-volume-presets",
            ["35"],
            "35%",
            "volume_set",
            {"volume_level": 0.35},
        ),
        (
            "humidifier",
            "on",
            {
                "humidity": 50,
                "min_humidity": 30,
                "max_humidity": 75,
                "target_humidity_step": 5,
            },
            "humidity-presets",
            ["20", "43", "50"],
            "50%",
            "set_humidity",
            {"humidity": 50},
        ),
        (
            "input_number",
            "-2.5",
            {"min": -5, "max": 0, "step": 0.5, "unit_of_measurement": "V"},
            "number-presets",
            ["-2.5", "-2.3", "1"],
            "-2.5V",
            "set_value",
            {"value": -2.5},
        ),
    ],
)
def test_favorite_exact_action_and_selection(
    domain, raw, attrs, feature, values, caption, service, data
):
    from custom_components.bticino_c300x.smart_home import tile

    entity = f"{domain}.demo"
    state = State(entity, raw, attrs)
    opts = form({"entity": entity, "features": feature, "presets": values})[0]
    cells = tile(0, entity, state, style=opts).decode().strip().split("\t")[16:]
    assert len(cells) == 1 and cells[0][0] == "S" and cells[0][11:] == caption
    call = AsyncMock()
    hass = SimpleNamespace(
        states={entity: state}, services=SimpleNamespace(async_call=call)
    )
    command = "!" + cells[0][1:11]
    asyncio.run(tiles.activate(hass, {tiles.TILES: [opts]}, entity, command))
    call.assert_awaited_once_with(
        domain, service, {"entity_id": entity, **data}, blocking=True
    )
    hass.states[entity] = State(entity, raw)
    with pytest.raises(ValueError):
        asyncio.run(tiles.activate(hass, {tiles.TILES: [opts]}, entity, command))
    assert call.await_count == 1


def test_media_seek_rejects_replaced_track_and_shows_reported_time():
    from custom_components.bticino_c300x.smart_home import tile

    entity = "media_player.room"
    attrs = {
        "supported_features": 50,
        "media_duration": 3700,
        "media_position": 75,
        "media_title": "Title",
    }
    state = State(entity, "playing", attrs)
    item = form(
        {
            "entity": entity,
            "features": "media-player-tracks",
            "secondary": "media-player-seek",
            "state_content": ["media_position", "media_duration"],
        }
    )[0]
    row = tile(0, entity, state, style=item).decode().strip().split("\t")
    assert row[4] == "1:15 / 1:01:40"
    assert [cell[11:] for cell in row[16:] if cell.startswith("B")] == [
        "Previous",
        "Next",
        "-15 s",
        "+15 s",
    ]
    hass = SimpleNamespace(
        states={entity: State(entity, "playing", attrs | {"media_title": "Other"})},
        services=SimpleNamespace(async_call=AsyncMock()),
    )
    with pytest.raises(ValueError):
        asyncio.run(
            tiles.activate(hass, {tiles.TILES: [item]}, entity, "^!" + row[-1][1:11])
        )
    hass.services.async_call.assert_not_awaited()

    refreshed = (
        tile(0, entity, hass.states[entity], style=item).decode().strip().split("\t")
    )
    asyncio.run(
        tiles.activate(hass, {tiles.TILES: [item]}, entity, "^!" + refreshed[-1][1:11])
    )
    hass.services.async_call.assert_awaited_once_with(
        "media_player",
        "media_seek",
        {"entity_id": entity, "seek_position": 90},
        blocking=True,
    )


def test_temperature_presets_follow_ha_unit_and_disable_invalid_targets():
    from custom_components.bticino_c300x.smart_home import tile

    entity = "climate.room"
    state = State(
        entity,
        "heat",
        {
            "supported_features": 1,
            "temperature": 70,
            "min_temp": 60,
            "max_temp": 80,
            "target_temp_step": 1,
        },
    )
    item = form(
        {
            "entity": entity,
            "features": "temperature-presets",
            "presets": ["20", "70", "73.5"],
        }
    )[0]
    cells = (
        tile(0, entity, state, style=item, temperature_unit="°F")
        .decode()
        .strip()
        .split("\t")[16:]
    )
    assert len(cells) == 1 and cells[0][11:] == "70 F"
    for value in (["NaN"], ["1e2"], ["20", "20.0"], ["20.1234"]):
        with pytest.raises(ValueError):
            form({**item, "presets": value})


def test_timer_live_progress_and_restarted_timer(monkeypatch):
    from datetime import timedelta

    from homeassistant.util import dt

    from custom_components.bticino_c300x.smart_home import tile

    now = dt.utcnow().replace(microsecond=0)
    monkeypatch.setattr(dt, "utcnow", lambda: now)
    entity = "timer.tea"
    item = form(
        {
            "entity": entity,
            "features": "timer-adjust",
            "secondary": "timer-progress",
            "state_content": ["remaining"],
        }
    )[0]
    attrs = {
        "duration": "0:02:00",
        "remaining": "0:02:00",
        "finishes_at": (now + timedelta(seconds=60)).isoformat(),
    }
    state = State(entity, "active", attrs)
    row = tile(0, entity, state, style=item).decode().strip().split("\t")
    assert row[4] == "1:00"
    assert row[-1] == "G500"
    key = "!" + row[17][1:11]
    resolve = tiles.panel_features.resolve
    assert resolve(state, "timer-adjust", key, item) == ("change", {"duration": 30})
    restarted = State(
        entity,
        "active",
        attrs | {"finishes_at": (now + timedelta(seconds=75)).isoformat()},
    )
    with pytest.raises(ValueError):
        resolve(restarted, "timer-adjust", key, item)
    now += timedelta(seconds=45)
    row = tile(0, entity, state, style=item).decode().strip().split("\t")
    assert row[4] == "0:15" and row[-1] == "G875"
    assert [s[11:] for s in row[16:] if s.startswith("B")] == ["+30 s"]
    paused = State(entity, "paused", attrs | {"remaining": "0:00:30"})
    assert tile(0, entity, paused, style=item).endswith(b"\tG750\n")
    assert not tiles.panel_features.buttons(paused, "timer-adjust", ())
    assert not tiles.panel_features.buttons(
        State(entity, "active", {}), "timer-adjust", ()
    )


def test_counter_signed_favorites_and_limits():
    from custom_components.bticino_c300x.smart_home import tile

    entity = "counter.balance"
    opts = form(
        {
            "entity": entity,
            "features": "counter-presets",
            "secondary": "counter-range",
            "presets": ["-3", "0", "7"],
        }
    )[0]
    state = State(entity, "-3", {"minimum": -3, "maximum": 3})
    row = tile(0, entity, state, style=opts).decode().strip().split("\t")
    assert row[-1] == "G0"
    assert row[16].startswith("S") and row[16].endswith("-3")
    assert row[17][11:] == "0"
    assert [
        c.service for c in tiles.panel_features.buttons(state, "counter-actions", ())
    ] == ["increment", "reset"]
    with pytest.raises(ValueError):
        form({**opts, "presets": ["-0.5"]})


@pytest.mark.parametrize("domain", ["select", "input_select"])
def test_option_steps_follow_current_order(domain):
    attrs = {"options": ["A", "B", "C", "D", "E"]}
    entity = f"{domain}.mode"
    state = State(entity, "D", attrs)
    buttons = tiles.panel_features.buttons
    choices = buttons(state, "select-step", ())
    assert [c.value for c in choices] == ["C", "E"]
    changed = State(entity, "E", attrs)
    assert [c.value for c in buttons(changed, "select-step", ())] == ["D"]
    with pytest.raises(ValueError):
        tiles.panel_features.resolve(
            State(entity, "B", attrs), "select-step", "!" + choices[0].key, {}
        )


def test_visibility_attribute_uses_raw_value_and_keeps_missing_hidden():
    entity = "light.test"
    settings = {
        "entity": entity,
        "visibility": "numeric_state",
        "visibility_attribute": "brightness",
        "above": 100,
    }
    row = form(tiles.editable(settings))[0]
    assert tiles.visible(row, State(entity, "on", {"brightness": 101}))
    assert not tiles.visible(row, State(entity, "on", {"brightness": 100}))
    assert not tiles.visible(row, State(entity, "on"))
    row = form(
        {
            "entity": entity,
            "visibility": "state_not",
            "visibility_attribute": "effect",
            "states": ["pulse"],
        }
    )[0]
    assert tiles.visible(row, State(entity, "on", {"effect": "glow"}))
    assert not tiles.visible(row, State(entity, "on"))
    assert not tiles.visible(row, State(entity, "on", {"effect": "pulse"}))
    for changes in (
        {"visibility_attribute": "access_token"},
        {"visibility_attribute": "fan_speed"},
        {"visibility": "never"},
    ):
        with pytest.raises(ValueError):
            tiles.validate([settings | changes], DOMAINS)


def test_import_intersects_visibility_and_preserves_editable_values():
    from custom_components.bticino_c300x import panel_tile_import

    entity = "sensor.test"

    def imported(*rules):
        card = {
            "entity": entity,
            "type": "tile",
            "visibility": [{"entity": entity, **rule} for rule in rules],
        }
        rows = panel_tile_import.merge([], {"row": ("Test", card)}, ["row"], DOMAINS)
        return form(rows[0])[0]

    numeric = {"condition": "numeric_state"}
    state = {"condition": "state"}
    row = imported(
        numeric | {"above": 0, "below": 8},
        numeric | {"above": 1},
        numeric | {"below": 7},
    )
    assert row == {
        "entity": entity,
        "visibility": "numeric_state",
        "above": 1,
        "below": 7,
    }
    for raw, expected in (("1", False), ("3", True), ("7", False)):
        assert tiles.visible(row, State(entity, raw)) is expected
    row = imported(
        state | {"state": ["dry", "rain", "snow"]},
        state | {"state": ["rain", "dry"]},
        state | {"state_not": "rain"},
    )
    assert row["states"] == ["dry"] and row["visibility"] == "state"
    row = imported(
        state | {"state_not": ["off", "unknown"]}, state | {"state_not": "off"}
    )
    assert row["states"] == ["off", "unknown"] and row["visibility"] == "state_not"
    for rules in (
        (state | {"state": "off"}, state | {"state": "on"}),
        (state | {"state": "off"}, numeric | {"above": 2}),
        (state | {"state": []},),
        (numeric | {"above": True},),
        (numeric | {"above": 3, "below": 2},),
        (numeric | {"above": 3, "extra": 4},),
        (numeric | {"above": 1}, numeric | {"entity": "sensor.other", "below": 4}),
        ({"condition": "user"},),
        (state | {"state": "on"},) * 17,
    ):
        with pytest.raises(ValueError):
            imported(*rules)


@pytest.mark.parametrize(
    "opts",
    [
        {"show_current": False, "show_forecast": False},
        {"forecast_type": "monthly"},
        {"round_temperature": "yes"},
        {"secondary_info_attribute": "access_token"},
    ],
)
def test_bad_weather_import_is_excluded(opts):
    from custom_components.bticino_c300x import panel_tile_import as importer

    dashboard = SimpleNamespace(
        async_load=AsyncMock(
            return_value={
                "views": [
                    {
                        "cards": [
                            {
                                "type": "weather-forecast",
                                "entity": "weather.home",
                                **opts,
                            }
                        ]
                    }
                ]
            }
        )
    )
    assert asyncio.run(importer.choices(dashboard)) == {}


def test_dashboard_load_failure_and_stale_selection():
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.bticino_c300x import panel_tile_import as importer

    dashboard = SimpleNamespace(
        async_load=AsyncMock(side_effect=[HomeAssistantError(), {}, {"views": []}])
    )
    for _ in range(3):
        assert asyncio.run(importer.choices(dashboard)) == {}
    current = [{"entity": "light.desk", "name": "Desk"}]
    with pytest.raises(ValueError):
        importer.merge(current, {}, ["stale"], DOMAINS)
    choices = {
        "a": ("First", {"type": "tile", "entity": "light.desk"}),
        "b": (
            "Second",
            {"type": "tile", "entity": "light.other", "code": {"name": "Override"}},
        ),
    }
    select = importer.selection({key: value[0] for key, value in choices.items()})
    with pytest.raises(ValueError):
        importer.merge(
            current, choices, select(["a", "b"]), DOMAINS, disable_unsupported=True
        )
    assert current == [{"entity": "light.desk", "name": "Desk"}]


def test_import_mixed_stack_keeps_only_supported_visible_cards():
    from custom_components.bticino_c300x import panel_tile_import as importer

    light = {"type": "button", "entity": "light.desk", "show_icon": False}
    stack = {
        "type": "vertical-stack",
        "cards": [
            {"type": "button", "entity": "light.first", "show_state": "yes"},
            {"type": "custom:chart", "entity": "sensor.power"},
            {"type": "picture-entity", "entity": "camera.entry", "image": "external"},
            {"type": "sensor", "entity": "sensor.power", "graph": "bar"},
            {"type": "thermostat", "entity": "climate.office", "features": "toggle"},
            {"type": "entity"},
            {"type": "grid", "visibility": [{"condition": "user"}], "cards": [light]},
            light,
        ],
    }
    dashboard = SimpleNamespace(
        async_load=AsyncMock(return_value={"views": [{"sections": [stack]}]})
    )
    choices = asyncio.run(importer.choices(dashboard))
    assert len(choices) == 1
    (saved,) = importer.merge([], choices, list(choices), DOMAINS)
    assert saved["entity"] == "light.desk" and saved["hide_icon"]
    assert saved["tap_action"] == "toggle"


def test_combined_gauges_share_one_scale():
    source = {
        "entity": "sensor.level",
        "features": [{"type": "gauge", "max": 200}, {"type": "bar-gauge", "max": 200}],
        "needle": True,
    }
    item = form(tiles.editable(source))[0]
    state = State("sensor.level", "50")
    assert tiles.feature_row(item, state, None, False) == "\tN250"
    assert tiles.feature_row(tiles.secondary(item), state, None, False) == "\tG250"
    source["features"][1]["max"] = 50
    with pytest.raises(ValueError):
        tiles.validate([source], DOMAINS)


def test_gauge_dashboard_segments_and_native_thresholds():
    from custom_components.bticino_c300x.smart_home import tile

    key = "sensor.level"
    feature = {"type": "bar-gauge", "severity": {"green": 0, "yellow": 20, "red": 50}}
    card = {"entity": key, "features": [feature]}

    def reading(raw):
        item = form(tiles.editable(card))[0]
        opts = tiles.settings({tiles.TILES: [item]})[key]
        return (
            tile(0, key, State(key, raw), style=opts).decode().strip().split("\t")[-1]
        )

    assert reading("20") == "G200#ffeb3b"
    assert reading("-1") == "G0"
    feature["segments"] = [
        {"from": 80, "color": "rgb(0, 0, 0)"},
        {"from": 20.5, "color": "#AbC"},
        {"from": 0, "color": "red"},
    ]
    assert reading("20.499") == "G205#ff0000"
    assert reading("20.5") == "G205#aabbcc"
    assert reading("120") == "G1000#000000"
    assert feature["segments"][0]["from"] == 80
    card["features"].insert(0, "trend-graph")
    assert reading("70") == "G700#aabbcc"


@pytest.mark.parametrize(
    "extra",
    [
        {"severity": {"orange": 1}},
        {"segments": "red"},
        {"segments": [{"from": 0}]},
        {"segments": [{"from": 0, "color": "#fff"}] * 2},
        {"segments": [{"from": 0, "color": "#fff0"}]},
        {"segments": [{"from": 0, "color": "not a color"}]},
        {"segments": [{"from": float("nan"), "color": "#fff"}]},
    ],
)
def test_gauge_rejects_invalid_colors_and_limits(extra):
    with pytest.raises(ValueError):
        tiles.validate(
            [{"entity": "sensor.level", "features": [{"type": "bar-gauge", **extra}]}],
            DOMAINS,
        )


@pytest.mark.parametrize(
    ("style", "expected"), [("buttons", "fan-speed-buttons"), ("slider", "fan-speed")]
)
def test_fan_speed_layout(style, expected):
    item = tiles.editable(
        {"entity": "fan.example", "features": [{"type": "fan-speed", "style": style}]}
    )
    assert item["features"] == expected
    assert form(item) == [item]


def test_mode_count_and_invalid_attributes():
    entity = "climate.example"
    row = {
        "entity": entity,
        "features": "climate-hvac-modes",
        "first_display": "dropdown",
    }
    modes = [f"mode{i}" for i in range(17)]
    state = State(entity, modes[-1], {"hvac_modes": modes})
    assert tiles.feature_row(row, state, lambda c: c.label, False).count("\t") == 16
    for changes in (
        {"first_choices": modes},
        {"first_display": "slider"},
        {"features": {"type": ""}},
        {"features": {"type": "climate-hvac-modes", "style": "dropdown"}},
        {"features": {"type": "fan-speed", "style": "unknown"}},
    ):
        with pytest.raises(ValueError):
            tiles.validate([row | changes], DOMAINS)


def test_ordered_feature_rows_round_trip_and_recheck_device():
    entity = "climate.example"
    source = {
        "entity": entity,
        "features": [
            {
                "type": "climate-hvac-modes",
                "hvac_modes": ["cool", "dry", "heat", "auto"],
            },
            {
                "type": "climate-fan-modes",
                "style": "dropdown",
                "fan_modes": ["high", "low"],
            },
        ],
    }
    row = tiles.editable(source)
    assert form(row) == [row]
    assert tiles.settings({tiles.TILES: [source]})[entity] == row
    state = State(
        entity,
        "heat",
        {
            "hvac_modes": ["heat", "dry", "cool", "auto", "off"],
            "fan_modes": ["low", "high"],
            "fan_mode": "low",
            "supported_features": 8,
        },
    )

    def cells(options):
        wire = tiles.feature_row(options, state, lambda c: c.label, False)
        assert wire.startswith("\tP")
        return wire[2:].split("\t")

    first = cells(row)
    second = cells(tiles.secondary(row))
    assert [v[11:] for v in first] == ["cool", "dry", "heat", "auto"]
    assert [v[11:] for v in second] == ["high", "low"]
    assert first[2][0] == second[1][0] == "S"
    command = "!" + first[-1][1:11]
    assert tiles.panel_features.resolve(state, row["features"], command, row) == (
        "set_hvac_mode",
        {"hvac_mode": "auto"},
    )
    for stale in (dict(row, first_choices=["dry"]), tiles.secondary(row)):
        with pytest.raises(ValueError):
            tiles.panel_features.resolve(state, stale["features"], command, stale)
    with pytest.raises(ValueError):
        tiles.panel_features.resolve(
            State(entity, "heat", {"hvac_modes": ["heat"]}),
            row["features"],
            command,
            row,
        )


@pytest.mark.parametrize(
    "data",
    [
        {"type": "timer-actions", "actions": []},
        {"type": "timer-actions", "actions": ["cancel", "cancel"]},
        {"type": "timer-actions", "actions": ["start", "turn_on"]},
        {"type": "timer-actions", "style": "dropdown"},
        {"type": "timer-actions", "actions": None},
        {"type": "timer-actions", "commands": ["finish"]},
        {"type": "timer-actions", "actions": [{}]},
        {"type": "timer-actions", "actions": ["start\n"]},
    ],
)
def test_command_selection_rejects_unavailable_or_ambiguous_values(data):
    with pytest.raises(ValueError):
        tiles.validate([{"entity": "timer.demo", "features": [data]}], DOMAINS)


@pytest.mark.parametrize(
    ("domain", "state", "flags", "feature", "name", "value", "expected"),
    [
        ("timer", "active", 0, "timer-actions", "actions", "finish", "finish"),
        ("counter", "2", 0, "counter-actions", "actions", "reset", "reset"),
        (
            "lawn_mower",
            "mowing",
            3,
            "lawn-mower-commands",
            "commands",
            "start_pause",
            "pause",
        ),
        (
            "vacuum",
            "cleaning",
            65535,
            "vacuum-commands",
            "commands",
            "return_home",
            "return_to_base",
        ),
        (
            "media_player",
            "playing",
            1,
            "media-player-playback",
            "controls",
            "media_play_pause",
            "media_pause",
        ),
        (
            "media_player",
            "paused",
            16384,
            "media-player-playback",
            "controls",
            "media_play",
            "media_play",
        ),
    ],
)
def test_selected_commands(domain, state, flags, feature, name, value, expected):
    entity = domain + ".demo"
    current = State(entity, state, {"supported_features": flags})
    row = tiles.editable(
        {"entity": entity, "features": [{"type": feature, name: [value]}]}
    )
    assert form(row) == [row]
    wire = tiles.feature_row(row, current, lambda c: c.label, False)
    assert wire.count("\t") == 1
    assert tiles.panel_features.resolve(current, feature, "!" + wire[2:12], row) == (
        expected,
        {},
    )


def test_playback_aliases_deduplicate_and_expire():
    state = State(
        "media_player.kitchen",
        "playing",
        {
            "supported_features": 1 | 8 | 16 | 32768 | 262144,
            "repeat": "one",
            "shuffle": False,
            "is_volume_muted": True,
        },
    )
    feature = "media-player-playback"
    opts = tiles.editable(
        {
            "entity": state.entity_id,
            "features": [
                {
                    "type": feature,
                    "controls": [
                        "media_pause",
                        "media_play_pause",
                        "repeat",
                        "shuffle",
                        "volume_mute",
                        "media_previous_track",
                    ],
                }
            ],
        }
    )
    row = tiles.feature_row(opts, state, lambda c: c.label, False)
    assert row.startswith("\tP")
    commands = ["!" + cell[1:11] for cell in row[2:].split("\t")]
    assert [
        tiles.panel_features.resolve(state, feature, key, opts) for key in commands
    ] == [
        ("media_pause", {}),
        ("repeat_set", {"repeat": "all"}),
        ("shuffle_set", {"shuffle": True}),
        ("volume_mute", {"is_volume_muted": False}),
        ("media_previous_track", {}),
    ]
    for key in commands:
        with pytest.raises(ValueError):
            tiles.panel_features.resolve(
                State(state.entity_id, "off"), feature, key, opts
            )


@pytest.mark.parametrize(
    ("config", "value", "expected", "wire"),
    [
        ({"color": "rgb(0, 17, 34)", "unit": "kW"}, "60", "60 kW", "A600"),
        ({"severity": {"green": 0, "yellow": 70}}, "71", "71", "A710#ffeb3b"),
        (
            {
                "severity": {"red": 0},
                "segments": [
                    {"from": 0, "color": "blue"},
                    {"from": 75, "label": "High", "color": "#fe7903"},
                ],
                "needle": True,
            },
            "75",
            "High",
            "N750:0#0000ff:750#fe7903",
        ),
    ],
)
def test_gauge_to_native_tile(config, value, expected, wire):
    from custom_components.bticino_c300x import panel_tile_import as importer
    from custom_components.bticino_c300x.smart_home import tile

    entity = "sensor.power"
    source = {"type": "gauge", "entity": entity, **config}
    dashboard = SimpleNamespace(
        async_load=AsyncMock(return_value={"views": [{"cards": [source]}]})
    )
    available = asyncio.run(importer.choices(dashboard))
    result = importer.merge([], available, list(available), DOMAINS)
    style = form(result[0])[0]
    assert style["features"] == "gauge"
    if "color" in config:
        assert style["color"] == "#001122"
    row = (
        tile(0, entity, State(entity, value), style=style).decode().strip().split("\t")
    )
    assert row[4] == expected and row[-1] == wire
    for invalid in ("not numeric", "unavailable", "nan"):
        assert not tile(0, entity, State(entity, invalid), style=style).endswith(
            (wire + "\n").encode()
        )
    assert source == {"type": "gauge", "entity": entity, **config}
