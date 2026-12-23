"""Wall editing is opt-in. The panel only returns visible menu choices."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er

from custom_components.bticino_c300x import panel_design as design
from custom_components.bticino_c300x.panel_access import ACCESS
from custom_components.bticino_c300x.panel_pages import ORDER, ROOMS
from custom_components.bticino_c300x.panel_tiles import TILES
from custom_components.bticino_c300x.smart_home import OPTION, WALL_EDIT


@pytest.fixture
def registry(monkeypatch):
    entries = {}
    monkeypatch.setattr(er, "async_get", lambda hass: SimpleNamespace(async_get=entries.get))
    return entries


def registered(domain="switch", hidden=None, category=None, device_class=None):
    return SimpleNamespace(
        domain=domain,
        hidden_by=hidden,
        entity_category=category,
        device_class=None,
        original_device_class=device_class,
    )


@pytest.fixture
def editor(registry):
    states = [
        State("light.lamp", "on"),
        State("sensor.temp", "21"),
        State("input_text.private", "secret", {"mode": "password"}),
    ]
    hass = SimpleNamespace(config_entries=Mock(), states=Mock())
    hass.states.get.side_effect = lambda key: next(
        (state for state in states if state.entity_id == key), None
    )
    hass.states.async_all.return_value = states
    entry = SimpleNamespace(
        options={WALL_EDIT: True, OPTION: {"favorites": ["light.lamp", "sensor.temp"]}}
    )
    d = design.Design(hass, entry, True, design.labels(True))
    d.render()
    return d


def press(d, *actions):
    for action in actions:
        frame = d.handle(f"D {d.generation} {action}\n".encode())
        assert all(len(line) < 1024 for line in frame.splitlines())
    return frame


def test_wall_search_leaves_out_hidden_config_and_diagnostic_entities(editor, registry):
    d = editor
    states = d.hass.states.async_all.return_value
    names = ("plain", "hidden", "setting", "probe")
    states += [State(f"switch.{name}", "off") for name in names]
    states.append(State("button.restart", "unknown"))
    registry.update(
        {
            "switch.plain": registered(),
            "switch.hidden": registered(hidden="user"),
            "switch.setting": registered(category="config"),
            "switch.probe": registered(category="diagnostic"),
            "button.restart": registered("button", None, "config", "restart"),
        }
    )

    def eligible(state):
        return state.domain in ("switch", "button")

    found = {key for _, _, key, _ in d.matches("", eligible)}
    assert found == {"switch.plain", "button.restart"}

    # A hit offered before the entity changed is refused when it is added.
    added = []
    d.browse("", eligible, added.append)
    d.offered = {0}
    keys = [key for key, _ in d.hits]
    registry["switch.plain"] = registered(category="diagnostic")
    with pytest.raises(ValueError):
        d.hit_callback(keys.index("switch.plain"))()
    d.hit_callback(keys.index("button.restart"))()
    assert added == ["button.restart"]
    d.picks = {(0, 1, 0): ("switch.hidden", eligible, added.append)}
    with pytest.raises(ValueError):
        d.selection(0, b"1.0")()
    d.key = "light.lamp"
    with pytest.raises(ValueError):
        d.replace_entity("switch.setting")
    assert added == ["button.restart"]


def test_editor_retains_only_panel_labels():
    for de in (False, True):
        selectors, names = design.labels(de)
        assert names["favorites"] and selectors["smart_home_return_after"]["options"]
        assert all(
            key.startswith("panel_") or key in ("smart_home_return_after", "clock_zones")
            for key in selectors
        )
        assert "Europe/Berlin" in selectors["clock_zones"]


def test_reorder_and_save(editor):
    d = editor
    assert b"DESIGN GRID 2 1" in d.render()
    press(d, "6 7")
    assert d.ids == ["sensor.temp", "light.lamp"]
    press(d, 7, 6, "6:Küche")
    assert d.draft["tiles"][0]["name"] == "Küche"
    assert TILES not in d.entry.options
    assert 3 not in d.actions
    press(d, 1, 3)
    d.hass.config_entries.async_update_entry.assert_not_called()
    assert press(d, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[OPTION]["favorites"] == d.ids
    assert opts[TILES] == [{"entity": "light.lamp", "name": "Küche"}]


def test_room_add_search_and_layout(editor):
    d = editor
    press(d, 22, "6:Raum", 24, 9, 9, 0, 25, 6, "6:temp", 7, 6, 6)
    assert d.room["columns"] == 3
    assert d.ids == ["sensor.temp"]
    press(d, 9, 6, 11, "7:10", 0, 10, 6)
    assert press(d, 1, 3, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[ROOMS][0]["entities"] == ["sensor.temp"]
    assert opts[TILES][0]["vertical"]
    assert opts[TILES][0]["above"] == 10


def test_order_undo_and_conflict(editor):
    d = editor
    d.draft["pages"]["climate"] = ["climate.home"]
    d.render()
    initial = d.tabs()
    press(d, "27 28")
    assert d.tabs() == [initial[1], initial[0], *initial[2:]]
    press(d, 2)
    assert d.tabs() == initial
    press(d, "27 28")
    d.entry.options[ORDER] = ["alarm"]
    assert b"Konflikt" in press(d, 3, 7)
    assert press(d, 0, 0, 7) == b"DESIGN END\n"
    d.hass.config_entries.async_update_entry.assert_not_called()


def test_exclude_unoffered_and_stale_actions(editor):
    d = editor
    initial = d.generation
    press(d, 6)
    d.handle(f"D {initial} 6\n".encode())
    assert d.view == d.tile
    for cmd in ("6:invalid", "6 7", "20", "3", "8:bad\nline"):
        with pytest.raises(ValueError):
            press(d, cmd)
    d.entry.options[WALL_EDIT] = False
    with pytest.raises(ValueError):
        press(d, 6)
    assert d.base == d.draft


def test_permissions_and_masked_preview(editor):
    d = editor
    d.draft["pages"]["favorites"].append("input_text.private")
    assert b"secret" not in d.render()
    d.entry.options[ACCESS] = ["lock.front"]
    d.rev = design.panel_design_validation.revision(d.entry)
    press(d, 3, 7)
    assert not d.saved
    d.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.parametrize("language", [True, False])
def test_each_tile_menu(editor, language):
    d = editor
    d.selectors, d.names = design.labels(language)
    press(d, 6)
    for i in range(6, 11):
        assert b"DESIGN SHOW" in press(d, i)
        press(d, 0)
    press(d, 7, 6, 8, 0, 8, 6, 9)
    assert d.item("light.lamp")["tap_action"] == "toggle"
    assert d.item("light.lamp")["features"] == "light-brightness"


def test_remove_last_from_preview(editor):
    d = editor
    press(d, 6, 11, 7, 42, 7)
    assert d.view == d.preview
    assert not d.ids
    press(d, 3, 7)
    assert not d.saved


def test_display_controls_and_preview(editor):
    d = editor
    press(d, 26, 7, 6, 1)
    assert b"Besucher" in press(d, 28)
    assert 26 not in d.actions
    press(d, 23, 7, 3, 7)
    assert d.saved
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts["smart_home_visitors"] is False
    assert opts["smart_home_return_after"] == "15"


def test_all_card_settings(editor):
    d = editor
    press(d, 22, "6:Test")
    for kind in design.panel_boards.KINDS:
        d.set_value(d.room, "card", kind)
        d.go(d.page_options)
        assert b"DESIGN SHOW" in d.render()
        press(d, 0)


def test_native_preview(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    init = b"!D10000000000000:0:0060\nDESIGN ON\n" + design.tile(
        0, "light.lamp", d.hass.states.get("light.lamp")
    )
    for frame in (d.render(), press(d, 6), press(d, 6)):
        image = subprocess.run(
            [binary, "--preview"],
            input=init + frame + b"+\n",
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout
        assert image.startswith(b"P6") and len(image) > 1024 * 600 * 3


def test_native_touch_save_and_reopen(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    d.generation = 0
    data = [
        b"!D10000000000000:0:0060\nDESIGN ON\n",
        design.tile(0, "light.lamp", d.hass.states.get("light.lamp")),
        b"+\n",
    ]
    commands = []

    def tap(x, y, action=None, drop=None):
        a, b = drop or (x, y)
        data.append(f"TOUCH {x} {y} {a} {b}\n".encode())
        if action is None:
            return
        command = (
            f"D {d.generation} {action}\n".encode() if action != "OPEN" else b"D OPEN\n"
        )
        commands.append(command)
        data.append(d.render() if action == "OPEN" else d.handle(command))

    tap(440, 38, "OPEN")
    # Create a clock from the second page of the gallery, then undo it.
    tap(890, 550, 22)
    tap(130, 235, 8)
    tap(964, 39, 5)
    tap(710, 125, 7)
    assert d.room["card"] == "clock"
    tap(540, 38, 2)
    assert not d.draft["rooms"]
    tap(480, 108, 42)
    tap(110, 155, 7)
    tap(124, 152, 6)
    tap(120, 108, 6)
    tap(120, 425, 12)
    tap(124, 154, 7)
    assert d.ids == ["light.lamp"]
    tap(90, 550, 1)
    tap(540, 38, 2)
    assert d.ids == ["sensor.temp"]
    tap(540, 38, 2)
    tap(205, 550, 28)
    tap(205, 550, "28 27", (80, 550))
    tap(540, 38, 2)
    tap(80, 550, 27)
    tap(207, 550, "28 27", (80, 550))
    tap(200, 550, 28)
    tap(454, 259, 6)
    tap(50, 37, 0)
    tap(140, 200, "6 7", (750, 200))
    tap(740, 200, 7)
    tap(110, 125, 6)
    tap(110, 125)
    tap(60, 270)
    tap(900, 533, "6:q")
    tap(90, 550, 1)
    tap(665, 38, 3)
    tap(704, 120, 7)
    result = subprocess.run(
        [binary, "--design-input"],
        input=b"".join(data),
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert result.stdout.splitlines() == b"".join(commands).splitlines()
    options = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    d.entry.options = options
    saved = d.entry.options
    assert saved[TILES] == [{"entity": "light.lamp", "name": "q"}]
    assert saved[OPTION]["favorites"] == ["sensor.temp", "light.lamp"]


def test_current_page_search_card_and_delete(editor):
    d = editor
    d.hass.states.async_all.return_value.append(State("climate.home", "heat"))
    assert b"DESIGN BAR" in d.start(3)
    assert d.page == "climate"
    assert b"Thermostat" in press(d, 25, 7)
    frame = press(d, 6)
    assert b"climate.home" in frame and b"light.lamp" not in frame
    press(d, 7)
    assert d.ids == ["climate.home"]
    press(d, 22, "6:Office", 25, 6, "6:lamp", 7, 6)
    assert d.ids == ["light.lamp"]
    press(d, "29 27")
    assert d.tabs() == [
        0,
        "favorites",
        "climate",
        design.panel_pages.VISITOR,
    ]
    press(d, 23, 7)
    assert not d.draft["rooms"]
    press(d, 2)
    assert d.page == 0 and d.ids == ["light.lamp"]
    with pytest.raises(ValueError):
        press(d, "6 27")
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[ROOMS][0]["position"] == 1


def test_wall_card_browser_lists_available_domains_only(editor):
    d = editor
    states = d.hass.states.async_all.return_value
    states.extend([State("calendar.family", "off"), State("todo.shopping", "2")])
    d.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    frame = press(d, 25, 7)
    assert b"\tKalender\t" in frame and b"\tAufgaben\t" in frame
    assert all(
        key not in frame for key in (b"\tTexthelfer\t", b"\tLicht\t", b"\tSensor\t")
    )
    row = next(line for line in frame.splitlines() if b"\tAufgaben\t" in line)
    frame = press(d, int(row.split()[1]))
    assert b"todo.shopping" in frame and b"calendar.family" not in frame
    press(d, 7)
    assert d.ids[-1] == "todo.shopping"
    assert press(d, 3, 7) == b"DESIGN SAVED\n"


@pytest.mark.parametrize("kind", design.panel_boards.KINDS)
def test_create_page_card_from_wall(editor, kind):
    d = editor
    frame = press(d, 22, 8)
    index = design.panel_boards.KINDS.index(kind)
    while index >= d.offset + d.capacity:
        frame = press(d, 5)
    assert design._text(d.label("board", kind)).encode() in frame
    press(d, 6 + index - d.offset)
    assert d.room.get("card", "tiles") == kind
    if kind == "markdown":
        press(d, "6:Willkommen", 1)
    elif kind == "map":
        # A map offers only entities with a position.
        d.hass.states.async_all.return_value.append(
            State("sensor.location", "home", {"latitude": 1, "longitude": 2})
        )
        assert b"sensor.temp" not in press(d, "6:temp")
        press(d, "6:location", 7)
    elif kind not in ("clock", "date"):
        assert d.view == d.results
        press(d, "6:temp", 7)
        if kind in ("conditional", "picture-elements", "picture-glance"):
            assert d.view == d.page_options
            if kind == "conditional":
                press(d, 7, 6, "8:21", 1)
            else:
                d.hass.states.async_all.return_value.append(State("image.plan", "ok"))
                press(d, "7:plan", 7, 1)
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    options = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert options[ROOMS][0].get("card", "tiles") == kind
    assert options[OPTION] == d.entry.options[OPTION]


def test_cross_page_drag_keeps_style_and_protects_destinations(editor):
    d = editor
    d.draft["tiles"] = [{"entity": "light.lamp", "vertical": True}]
    d.draft["pages"].update(climate=["climate.home"], lights=["light.other"])
    d.render()
    before = d.ids.copy()
    assert b"unpassend" in press(d, "6 29")
    assert d.ids == before
    assert b"DESIGN SAMPLE 1" in press(d, "6 28")
    assert d.page == "lights" and d.ids == ["light.other", "light.lamp"]
    assert d.draft["pages"]["favorites"] == ["sensor.temp"]
    assert d.item("light.lamp")["vertical"]
    press(d, 2)
    assert d.page == "favorites" and d.ids == before


def test_drag_to_next_bank_and_back(editor):
    d = editor
    d.draft["rooms"].append(
        {"name": "Room", "entities": d.ids.copy(), "columns": 1, "rows": 1}
    )
    assert b"DESIGN SAMPLE 0" in d.start(7)
    assert b"DESIGN SAMPLE 0" in press(d, "6 5")
    assert d.offset == 1 and d.ids == ["sensor.temp", "light.lamp"]
    press(d, "6 4")
    assert d.offset == 0 and d.ids == ["light.lamp", "sensor.temp"]
    press(d, 5, 6)
    assert b"DESIGN SAMPLE 0" in press(d, 11, 7)
    assert d.offset == 0 and d.ids == ["light.lamp"]
    press(d, 2)
    assert d.offset == 1 and d.ids == ["light.lamp", "sensor.temp"]


def test_preview_icons_and_colours(editor):
    d = editor
    assert b"DESIGN ICON 2" in press(d, 6, 6, 7)
    assert b"mdi:lightbulb" in press(d, "6:lightbulb")
    assert b"swatch" in press(d, 0, 8)
    press(d, 7, 0)
    assert b"DESIGN SAMPLE 0" in press(d, 0)


def test_automatic_area_tiles_are_previewed_until_pinned(editor, monkeypatch):
    d = editor
    d.draft["rooms"] = [{"name": "Room", "entities": ["light.lamp"], "area": "room"}]
    monkeypatch.setattr(
        design.panel_pages,
        "automatic",
        lambda hass, area, pinned, limit: [
            k for k in ["sensor.temp"] if k not in pinned
        ],
    )
    assert b"Auto" in d.start(7)
    assert b"fixieren" in press(d, "7 6")
    assert b"fixieren" in press(d, "6 7")
    assert d.ids == ["light.lamp"]
    press(d, 7, 6)
    assert d.ids == ["light.lamp", "sensor.temp"] and d.view == d.tile
    press(d, 2)
    assert d.ids == ["light.lamp"]
    assert ACCESS not in d.entry.options


def test_automatic_alarm_order_and_rights(editor):
    d = editor
    alarms = ["alarm_control_panel.home", "alarm_control_panel.office"]
    d.draft["pages"]["favorites"].extend(alarms)
    d.start(5)
    assert b"Auto" in press(d, 8)
    assert "alarm" in d.tabs() and d.tabs().count("alarm") == 1
    assert not d.ids
    press(d, 7, 6)
    assert d.ids == alarms
    press(d, 1)
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[OPTION]["alarm"] == alarms and ACCESS not in opts


def test_suggestions_scope_and_draft(editor):
    d = editor
    assert b"input_text.private" not in press(d, 25, 6, 7)
    d.start(1)
    assert b"DESIGN SEARCH 6" in press(d, 25, 6)
    assert b"light.lamp" in press(d, "6 ?1:la")
    assert b"sensor.temp" not in press(d, "6 ?2:")
    with pytest.raises(ValueError):
        press(d, "6 !1.0")
    assert not d.ids
    press(d, "6 !2.0", 6)
    assert d.ids == ["light.lamp"]
    assert b"DESIGN CARD" in press(d, 6)
    assert 3 not in d.actions
    press(d, 1)
    assert 3 in d.actions
    assert b"DESIGN LIST" in press(d, 25, 6, 7)
    assert b"light.lamp" not in d.render()
    d.hass.config_entries.async_update_entry.assert_not_called()


def test_native_keyboard_picks_live_result(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "light.lamp", d.hass.states.get("light.lamp"))
        + b"+\n"
    )
    data += d.start(1) + b"TOUCH 390 36 390 36\n" + press(d, 25)
    data += b"TOUCH 100 122 100 122\n" + press(d, 6)
    generation = d.generation
    data += b"TOUCH 100 122 100 122\n" + press(d, "6 ?1:")
    data += b"TOUCH 764 350 764 350\n" + press(d, "6 ?2:l")
    data += b"TOUCH 145 35 145 35\n" + press(d, "6 !2.0")
    data += b"TOUCH 110 100 110 100\n" + press(d, 6)
    result = subprocess.run(
        [binary, "--design-input"],
        input=data,
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert result.stdout.splitlines() == [
        f"D {generation - 2} 25".encode(),
        f"D {generation - 1} 6".encode(),
        *[f"D {generation} 6 {v}".encode() for v in ("?1:", "?2:l", "!2.0")],
        f"D {generation + 1} 6".encode(),
    ]


def test_map_insertion_and_cross_page_filter(editor):
    d = editor
    location = State("sensor.location", "home", {"latitude": 1, "longitude": 2})
    states = d.hass.states.async_all.return_value
    states.append(location)
    d.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    press(d, 22, "6:Map")
    d.set_value(d.room, "card", "map")
    d.render()
    frame = press(d, 25, 6, 7)
    # Only entities the map can place are offered.
    assert (
        b"sensor.location" in frame
        and b"sensor.temp" not in frame
        and b"light.lamp" not in frame
    )
    press(d, 7, 6, 27)
    assert b"unpassend" in press(d, "6 28")
    assert press(d, 3, 7) == b"DESIGN SAVED\n"


def test_feature_values_and_custom_colour(editor):
    d = editor
    d.draft["tiles"] = [
        {
            "entity": "light.lamp",
            "features": "light-color-favorites",
            "colors": ["#456123"],
        }
    ]
    press(d, 6, 6, 8, "6:#1234ff")
    item = d.item("light.lamp")
    assert item["color"] == "#1234ff"
    d.set_value(item, "secondary", "toggle")
    assert d.item("light.lamp")["colors"] == ["#456123"]
    press(d, 1, 3, 7)
    assert d.saved


def test_wall_markdown_edit_preserves_long_lines(editor):
    d = editor
    press(d, 22, "6:Notes")
    d.set_value(d.room, "card", "markdown")
    d.room["settings"]["content"] = "x" * 96 + " tail\nNext"
    d.go(d.page_options)
    d.render()
    press(d, 7, "7: edited", "10:Another line", 1, 3, 7)
    assert d.saved
    assert d.room["settings"]["content"] == "x" * 96 + " edited\nNext\nAnother line"


def test_undo_special_page(editor):
    d = editor
    d.start(design.panel_pages.PAGE_COUNT + 1)
    press(d, 23, 7, 2)
    assert d.view == d.visitors
    assert d.draft == d.base


def test_pencil_tracks_open_room_after_options_change(editor):
    entry = editor.entry
    previous = {"name": "Hall"}
    entry.options[ROOMS] = [
        {"name": "Office", "entities": ["sensor.temp"]},
        {"name": "Hall", "entities": ["light.lamp"]},
    ]
    d = design.Design(editor.hass, entry, False, design.labels(False))
    d.start(len(design.PAGES), previous=previous)
    assert d.page == 1 and d.ids == ["light.lamp"]
    entry.options[ROOMS].pop()
    d = design.Design(editor.hass, entry, False, design.labels(False))
    assert b"Page changed" in d.start(len(design.PAGES), previous=previous)
    assert d.view == d.choose_page
    press(d, 7)
    assert d.page == 0 and d.ids == ["sensor.temp"]


def test_visitors_only_keeps_one_page_and_can_add_tiles(editor):
    entry = editor.entry
    entry.options.pop(OPTION)
    d = design.Design(editor.hass, entry, False, design.labels(False))
    index = design.panel_pages.PAGE_COUNT + 1
    d.start(index)
    press(d, 23, 7)
    assert not d.closed and d.notice == "Keep at least one page"
    editor.hass.config_entries.async_update_entry.assert_not_called()
    press(d, 0)
    assert d.page_index == index
    press(d, 22, 9)
    assert d.view == d.preview


def test_edit_nested_tile_uses_shared_fields(editor):
    entry = editor.entry
    entry.options[TILES] = [
        {
            "entity": "light.lamp",
            "code": {
                "grid_options": {"rows": 1, "columns": 7},
                "features": [{"type": "light-brightness"}],
                "tap_action": {"action": "toggle"},
            },
        }
    ]
    d = design.Design(editor.hass, entry, False, design.labels(False))
    d.start(0)
    press(d, 6, 6, "6:Desk", 1, 3, 7)
    saved = editor.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert saved[TILES] == [
        {
            "entity": "light.lamp",
            "name": "Desk",
            "size": "compact",
            "width": 7,
            "features": "light-brightness",
            "tap_action": "toggle",
        }
    ]


def test_move_and_copy_to_distant_tabs(editor):
    d = editor
    d.draft["pages"].update(
        lights=["light.lamp"],
        shades=["cover.window"],
        more=[f"sensor.full_{i}" for i in range(16)],
    )
    d.draft["rooms"] = [
        {"name": f"Room {i}", "entities": [f"sensor.room_{i}"]} for i in range(5)
    ]
    d.draft["tiles"] = [{"entity": "light.lamp", "size": "compact"}]
    original = d.tabs()
    d.render()
    targets = press(d, 6, 12)
    assert b"Room 4" in targets and b"Room 0" in targets and 11 not in d.actions
    press(d, 10)
    assert d.page == 4 and d.ids[-1] == "light.lamp"
    assert d.draft["pages"]["favorites"] == ["sensor.temp"]
    press(d, 2, 6, 13, 10)
    assert d.page == 4 and d.ids[-1] == "light.lamp"
    assert d.draft["pages"]["favorites"] == ["light.lamp", "sensor.temp"]
    assert d.item("light.lamp")["size"] == "compact"
    press(d, 2, "27 41", 5, 7)
    assert d.tabs() == original[1:] + original[:1]
    press(d, 2)
    assert d.tabs() == original
    with pytest.raises(ValueError):
        press(d, "6 41")
    d.hass.config_entries.async_update_entry.assert_not_called()


def test_last_tile_can_copy_but_not_empty_a_special_card(editor):
    d = editor
    d.draft["rooms"] = [
        {"name": "Room", "card": "entities", "entities": ["switch.wall"]}
    ]
    d.start(7)
    frame = press(d, 6)
    assert b"kopieren" in frame and b"verschieben" not in frame
    press(d, 12, 6)
    assert d.page == "favorites" and d.ids[-1] == "switch.wall"
    assert d.draft["rooms"][0]["entities"] == ["switch.wall"]


def test_native_drag_tab_to_overflow(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    d.draft["pages"].update(lights=["light.other"], shades=["cover.window"])
    d.draft["rooms"] = [
        {"name": f"Room {i}", "entities": [f"sensor.room_{i}"]} for i in range(5)
    ]
    d.draft["tiles"] = [{"entity": "light.lamp", "name": "A" * 48}]
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "light.lamp", d.hass.states.get("light.lamp"))
        + b"+\nTOUCH 440 38 440 38\n"
        + d.render()
    )
    expected = [b"D OPEN"]
    for coords, action in [
        ("80 550 825 550", "27 41"),
        ("695 455 695 455", 13),
        ("120 140 120 140", 6),
        ("100 422 100 422", 12),
        ("700 340 700 340", 11),
    ]:
        expected.append(f"D {d.generation} {action}".encode())
        data += f"TOUCH {coords}\n".encode() + press(d, action)
    result = subprocess.run(
        [binary, "--design-input"],
        input=data,
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert result.stdout.splitlines() == expected
    assert d.page == 4 and d.ids[-1] == "light.lamp"


def test_dedicated_tabs_save_and_restore(editor):
    from custom_components.bticino_c300x.panel_session import PanelSession

    d = editor
    d.entry.options[design.POWER] = True
    d = design.Design(d.hass, d.entry, True, design.labels(True))
    pages = design.panel_pages
    frame = d.start(pages.VISITOR)
    assert b"DESIGN BAR 2 " in frame
    assert "more" not in d.tabs()
    press(d, "29 27")
    assert d.tabs()[0] == pages.VISITOR
    press(d, 29, "29 28")
    assert d.tabs()[:2] == [pages.VISITOR, pages.ENERGY]
    press(d, 2)
    assert d.tabs()[-1] == pages.ENERGY
    press(d, "29 28", 3, 7)
    d.entry.options = d.hass.config_entries.async_update_entry.call_args.kwargs[
        "options"
    ]
    layout = SimpleNamespace(entry=d.entry, hass=d.hass)
    PanelSession._layout(layout)
    assert layout.tabs == [pages.VISITOR, pages.ENERGY, 0]
    reopened = design.Design(d.hass, d.entry, True, design.labels(True))
    assert reopened.tabs() == d.tabs()
    reopened.start(0)
    assert b"unpassend" in press(reopened, "6 27")


def test_add_room_page(editor, monkeypatch):
    from custom_components.bticino_c300x import panel_design_canvas as canvas

    area = SimpleNamespace(name="Office", id="office")
    monkeypatch.setattr(
        canvas.ar,
        "async_get",
        lambda h: SimpleNamespace(async_list_areas=lambda: [area]),
    )
    monkeypatch.setattr(design.panel_pages, "automatic", lambda *a: ["sensor.temp"])
    d = editor
    frame = press(d, 22)
    assert (
        b"Raumseite" in frame and b"Eigene Seite" in frame and b"Standardseite" in frame
    )
    assert b"Auto" in press(d, 7, 6)
    assert d.room["area"] == "office" and d.room["name"] == "Office"
    assert 42 not in d.actions
    press(d, 3, 7)
    assert d.saved


def test_remove_only_one_copy(editor):
    d = editor
    d.draft["pages"]["lights"] = ["light.lamp"]
    d.render()
    press(d, 42, 6)
    assert d.ids[0] == "light.lamp"
    press(d, 42, 7)
    assert d.ids == ["sensor.temp"] and d.draft["pages"]["lights"] == ["light.lamp"]
    press(d, 2)
    assert d.ids[0] == "light.lamp"


def test_empty_tile_room_save_reopen_and_move(editor):
    d = editor
    d.draft["pages"]["lights"] = ["light.other"]
    press(d, 22, "6:Office", 3, 7)
    assert d.saved
    d.entry.options = d.hass.config_entries.async_update_entry.call_args.kwargs[
        "options"
    ]
    assert d.entry.options[ROOMS][0]["entities"] == []
    d = design.Design(d.hass, d.entry, True, design.labels(True))
    d.start(7)
    press(d, 25, 6, "6:lamp", 7, 6)
    assert d.ids == ["light.lamp"]
    press(d, "6 28")
    assert d.page == "lights" and d.ids == ["light.other", "light.lamp"]
    assert d.draft["rooms"][0]["entities"] == []
    press(d, 2, 42, 7)
    assert not d.ids
    press(d, 2)
    assert d.ids == ["light.lamp"]


@pytest.mark.parametrize(
    "key", [*design.PAGES, design.panel_pages.ENERGY, design.panel_pages.VISITOR]
)
def test_remove_and_restore_each_standard_page(editor, key):
    from custom_components.bticino_c300x.panel_session import PanelSession

    entry = editor.entry
    entry.options[OPTION].update(
        more=["sensor.a"],
        lights=["light.x"],
        climate=["climate.x"],
        shades=["cover.x"],
        alarm=["alarm_control_panel.home"],
        cameras=["camera.x"],
    )
    entry.options[design.POWER] = True
    index = key if isinstance(key, int) else list(design.PAGES).index(key)
    d = design.Design(editor.hass, entry, True, design.labels(True))
    d.start(index)
    old = d.tabs()
    press(d, 23, 7)
    assert d.tabs() == [k for k in old if k != key]
    press(d, 3, 7)
    assert d.saved
    entry.options = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    layout = SimpleNamespace(entry=entry, hass=d.hass)
    PanelSession._layout(layout)
    assert index not in layout.tabs
    d = design.Design(editor.hass, entry, True, design.labels(True))
    d.start(layout.tabs[0])
    assert key not in d.tabs()
    assert key in d.available_pages()
    press(d, 22, 9 + d.available_pages().index(key))
    assert key in d.tabs()
    press(d, 3, 7)
    assert d.saved


def test_energy_template_and_protected_alarm(editor):
    from custom_components.bticino_c300x.panel_options import ALARM_FAV

    d = editor
    assert d.tabs() == ["favorites", design.panel_pages.VISITOR]
    assert b"Energie" in press(d, 22, 5, 6)
    assert d.draft["display"][design.POWER]
    d.entry.options[ALARM_FAV] = True
    d.start(design.panel_pages.ALARM)
    assert b"Alarmfavorit" in press(d, 23, 7)
    assert "alarm" in d.tabs()


def test_keep_only_custom_page_after_save(editor):
    from custom_components.bticino_c300x.panel_session import PanelSession

    d = editor
    press(d, 22, "6:Office")
    for key in list(d.tabs()):
        if key != 0:
            d.open_page(key)
            d.render()
            press(d, 23, 7)
    assert d.tabs() == [0]
    press(d, 3, 7)
    assert d.saved
    d.entry.options = d.hass.config_entries.async_update_entry.call_args.kwargs[
        "options"
    ]
    layout = SimpleNamespace(entry=d.entry, hass=d.hass)
    PanelSession._layout(layout)
    assert list(layout.tabs) == [len(design.PAGES)]
    reopened = design.Design(d.hass, d.entry, True, design.labels(True))
    reopened.start(len(design.PAGES))
    assert reopened.tabs() == [0]
    assert reopened.name(0) == "Office"


def test_change_entity_in_place_with_live_suggestions(editor):
    d = editor
    d.draft["pages"]["favorites"] = ["light.lamp"]
    d.render()
    press(d, 6, 6, 12)
    assert d.view == d.results
    hint = press(d, "6 ?1:temp")
    assert b"sensor.temp" in hint and b"private" not in hint
    press(d, "6 !1.0")
    assert d.view == d.tile and d.key == "sensor.temp"
    assert d.ids == ["sensor.temp"]
    press(d, 1, 2)
    assert d.ids == ["light.lamp"]
    press(d, 6, 6, 12, 7, 1, 3, 7)
    assert d.saved
    assert d.hass.config_entries.async_update_entry.call_args.kwargs["options"][OPTION][
        "favorites"
    ] == ["sensor.temp"]


def test_replace_entity_keeps_position_without_copying_actions(editor):
    d = editor
    press(d, 22, "6:Room")
    d.room["entities"] = ["sensor.temp", "sensor.other"]
    d.room["settings"] = {"positions": {"sensor.temp": [25, 30]}}
    d.draft["tiles"] = [{"entity": "sensor.temp", "name": "Old"}]
    d.render()
    press(d, 6, 6, 12, 7)
    assert d.ids == ["light.lamp", "sensor.other"]
    assert d.room["settings"]["positions"] == {"light.lamp": [25, 30]}
    assert d.item("light.lamp") == {"entity": "light.lamp"}
    assert d.item("sensor.temp")["name"] == "Old"


def test_active_tabs_and_contextual_settings(editor):
    d = editor
    assert d.tabs() == ["favorites", design.panel_pages.VISITOR]
    frame = press(d, 22)
    assert b"Besucher" not in frame and b"Favoriten" not in frame
    assert b"Klima" in frame and b"Energie" in press(d, 5)
    press(d, 4, 13)
    assert d.page == "cameras"
    assert b"Wiedergabe" in press(d, 24)
    press(d, 1, 27)
    assert "cameras" not in d.tabs()
    visitor = press(d, 28)
    assert (
        b"verpasste" in visitor
        and b"Kopfzeile" not in visitor
        and b"Energie" not in visitor
    )
    press(d, 6, 3, 7)
    assert d.hass.config_entries.async_update_entry.call_args.kwargs["options"][
        "smart_home_missed_only"
    ]


def test_alarm_panel_and_ha_share_one_draft(editor):
    import asyncio
    from types import SimpleNamespace

    from custom_components.bticino_c300x.panel_options import ALARM_ACTION
    from custom_components.bticino_c300x.panel_visitors import MISSED_ONLY
    from tests.test_config_flow_helpers import _options_flow

    d = editor
    alarm, second, action = (
        "alarm_control_panel.home",
        "alarm_control_panel.garage",
        "script.leave",
    )
    states = [
        State(alarm, "disarmed"),
        State(second, "disarmed"),
        State(action, "off"),
        State("lock.gate", "locked"),
    ]
    d.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    d.hass.states.async_all.return_value = states
    frame = d.start(design.panel_pages.ALARM)
    assert b"DESIGN SEARCH 6" in frame and b"DESIGN SEARCH 7" in frame
    hits = press(d, "6 ?1:home")
    assert alarm.encode() in hits and action.encode() not in hits
    press(d, "6 !1.0")
    hits = press(d, "7 ?2:")
    assert (
        action.encode() in hits
        and b"lock.gate" not in hits
        and alarm.encode() not in hits
    )
    press(d, "7 !2.0")
    assert ALARM_ACTION not in d.entry.options
    press(d, 2)
    assert d.view == d.alarm_settings and d.ids == [alarm]
    assert d.draft["display"][ALARM_ACTION] is None
    press(d, "7 ?3:leave", "7 !3.0", 3, 7)
    assert d.saved
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert ACCESS not in opts
    entry = SimpleNamespace(
        entry_id="entry", data={}, options=dict(opts),
        runtime_data=SimpleNamespace(smart_home=object()),
    )
    flow = _options_flow(entry)
    flow.hass.states = SimpleNamespace(get=lambda key: None)
    form = asyncio.run(flow.async_step_panel_pages())["data_schema"]
    data = form({})
    security = next(row["security"] for row in data["pages"] if row["name"] == "alarm")
    assert security == {ALARM_ACTION: action, "smart_home_alarmo": False, "security_items": [alarm]}
    next(row["visitors"] for row in data["pages"] if "visitors" in row)["panel_visit_filter"] = "missed"
    security["security_items"] = [second, alarm]
    asyncio.run(flow.async_step_panel_pages(data))
    d.entry.options = entry.options
    reopened = design.Design(d.hass, d.entry, True, design.labels(True))
    reopened.start(design.panel_pages.ALARM)
    assert reopened.ids == [second, alarm]
    assert reopened.draft["display"][MISSED_ONLY]
    assert reopened.draft["display"][ALARM_ACTION] == action
    press(reopened, 8, 3, 7)
    assert reopened.saved
    assert (
        ALARM_ACTION
        not in d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    )


def test_alarm_selection_preserves_authorized_alarm(editor):
    old, new = "alarm_control_panel.old", "alarm_control_panel.new"
    editor.entry.options[OPTION]["alarm"] = [old]
    editor.entry.options[ACCESS] = [old]
    state = State(new, "disarmed")
    editor.hass.states.get.side_effect = {new: state}.get
    editor.hass.states.async_all.return_value = [state]
    d = design.Design(editor.hass, editor.entry, True, design.labels(True))
    d.start(design.panel_pages.ALARM)
    press(d, "6 ?1:new", "6 !1.0", 3, 7)
    assert d.saved
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[ACCESS] == [old]
    assert opts[OPTION]["alarm"] == [new, old]


def test_wall_add_sixteenth_favorite_and_save(editor):
    d = editor
    d.draft["pages"]["favorites"] = [f"sensor.temp_{i}" for i in range(15)]
    assert b"DESIGN GRID 4 4" in d.render()
    assert 25 in d.actions
    frame = press(d, 25, 6, "6:lamp", 7, 6)
    assert b"DESIGN PINNED 16" in frame
    assert 25 not in d.actions
    assert d.ids[15] == "light.lamp"
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    assert (
        d.hass.config_entries.async_update_entry.call_args.kwargs["options"][OPTION][
            "favorites"
        ]
        == d.ids
    )


def test_wall_rename_redirects_page_gesture(editor):
    editor.new_page("Office")
    editor.draft["tiles"] = [{"entity": "light.lamp", "hold_action": "navigate:room:Office"}]
    editor.go(editor.settings)
    editor.render()
    press(editor, "6:Study")
    editor.save()
    options = editor.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert options["smart_home_tiles"][0]["hold_action"] == "navigate:room:Study"


def test_wall_rename_checks_other_pages_immediately(editor):
    editor.new_page("Hall")
    editor.new_page("Office")
    editor.go(editor.settings)
    editor.render()
    press(editor, "6:hALL")
    assert editor.room["name"] == "Office"
    assert "vergeben" in editor.notice
    press(editor, "6:OFFICE")
    assert editor.room["name"] == "OFFICE"


def test_an_open_options_dialog_does_not_block_the_wall_save(editor):
    # HA keeps a dialog left by a reloaded page until it restarts. Each options
    # area saves at once and keeps every value it did not change.
    editor.entry.entry_id = "hall"
    editor.hass.config_entries.options.async_progress_by_handler.return_value = [{"handler": "hall"}]
    editor.new_page("Office")
    editor.save()
    assert editor.saved and not editor.notice
    assert editor.hass.config_entries.async_update_entry.call_args.kwargs["options"][ROOMS][0]["name"] == "Office"


def browse_lights(d):
    states = {
        f"light.demo_{i:03d}": State(f"light.demo_{i:03d}", "on") for i in range(120)
    }
    d.hass.states.get.side_effect = states.get
    d.hass.states.async_all.return_value = list(states.values())
    d.start(1)
    return states, press(d, 25, 6, 7)


def test_browse_windows_keep_order_and_validate_selection(editor):
    d = editor
    states, frame = browse_lights(d)
    assert b"DESIGN LIST 120" in frame and frame.count(b"DESIGN HIT") == 16
    assert b"light.demo_016" not in frame and 5 not in d.actions
    generation = d.generation
    with pytest.raises(ValueError):
        press(d, 7 + 32)
    for start in (16, 48, 32, 112):
        block = press(d, f"LIST {start}")
        assert f"light.demo_{start:03d}".encode() in block
        assert d.generation == generation
    d.hass.states.async_all.assert_called_once()
    del states["light.demo_119"]
    press(d, 7 + 119)
    assert not d.ids
    assert d.handle(f"D {generation} LIST 16\n".encode()) == b""
    press(d, "6:demo 096", 7, 6)
    assert d.ids == ["light.demo_096"]


def test_native_browse_scroll_and_select(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    _, frame = browse_lights(d)
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "sensor.demo", State("sensor.demo", "1"))
        + b"+\n"
        + frame
    )

    def scroll(gestures):
        # Deliberately deliver each reply after the flick has settled.
        stream = data
        replies = []
        for gesture in gestures:
            stream += gesture + b"SETTLE\nSCROLL\n"
            out = run(stream)
            for msg in out[len(replies) : -1]:
                assert msg.startswith(f"D {d.generation} LIST ".encode()), out
                replies.append(msg)
                stream += d.handle(msg + b"\n")
            assert out[-1].startswith(b"Y "), out
            y = int(out[-1].split()[1])
            replies.append(out[-1])
            for _ in range(4):
                pending = run(stream)[len(replies) :]
                if not pending:
                    break
                for msg in pending:
                    assert msg.startswith(f"D {d.generation} LIST ".encode()), pending
                    stream += d.handle(msg + b"\n")
                    replies.append(msg)
            else:
                pytest.fail("Scroll did not settle")
        return stream, replies, y

    def run(stream):
        return subprocess.run(
            [binary, "--design-input"],
            input=stream,
            check=True,
            capture_output=True,
            timeout=5,
        ).stdout.splitlines()

    down = b"TOUCH 310 482 310 180\n"
    up = b"TOUCH 310 200 310 366\n"
    stream, replies, end = scroll([down, down, down])
    assert end == (120 - 7) * 54
    assert run(stream + b"TOUCH 310 482 310 482\n") == [
        *replies,
        f"D {d.generation} 126".encode(),
    ]
    assert run(stream + b"TOUCH 310 108 310 108\n") == [
        *replies,
        f"D {d.generation} 6 ?1:".encode(),
    ]
    stream, replies, y = scroll([down, up])
    positions = [int(msg.split()[1]) for msg in replies if msg.startswith(b"Y ")]
    assert positions[0] > y > 0
    assert positions[0] > 16 * 54
    # Tap the middle of a row after the list reversed direction.
    index = y // 54 + 3
    tap_y = 134 + index * 54 + 25 - y
    out = run(stream + f"TOUCH 310 {tap_y} 310 {tap_y}\n".encode())
    assert out == [*replies, f"D {d.generation} {7 + index}".encode()]
    d.handle(out[-1] + b"\n")
    press(d, 6)
    assert d.ids == [f"light.demo_{index:03d}"]


def test_native_touch_stops_a_coasting_list(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    _, frame = browse_lights(d)
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "sensor.demo", State("sensor.demo", "1"))
        + b"+\n"
        + frame
        + b"TOUCH 310 482 310 180\nTOUCH 310 300 310 300\nSETTLE\nSCROLL\n"
    )
    out = subprocess.run(
        [binary, "--design-input"],
        input=data,
        check=True,
        capture_output=True,
        timeout=5,
    ).stdout.splitlines()
    # The tap only stops the glide; it neither selects nor lets it run on.
    assert all(b" LIST " in msg for msg in out[:-1]), out
    assert 0 < int(out[-1].split()[1]) < 16 * 54


@pytest.mark.parametrize("assist", [True, False])
def test_wall_interactions_offer_real_pages(editor, monkeypatch, assist):
    monkeypatch.setattr(
        "custom_components.bticino_c300x.panel_voice.display_satellite", lambda entry: object()
    )
    d = editor
    d.entry.options["smart_home_assist"] = assist
    d.draft["pages"]["shades"] = ["cover.demo"]
    frame = press(d, 6, 7, 6)
    assert (b"Assist" in frame) is assist
    assert b"Einschalten" in frame
    target = ("Seite / " + d.name("shades")).encode()
    while (
        not any(
            target in line and line.split()[1].isdigit() for line in frame.splitlines()
        )
        and 5 in d.actions
    ):
        frame = press(d, 5)
    assert target in frame
    action = next(
        line.split()[1]
        for line in frame.splitlines()
        if target in line and line.split()[1].isdigit()
    )
    press(d, int(action))
    assert d.item("light.lamp")["tap_action"] == "navigate:shades"


def test_wall_favorite_values_validate_before_saving(editor):
    d = editor
    d.draft["tiles"] = [
        {"entity": "light.lamp", "features": "light-brightness-presets"}
    ]
    assert b"1-3, %" in press(d, 6, 8)
    press(d, "8:15,120")
    assert "presets" not in d.item("light.lamp")
    press(d, "8:15, 50, 90", 1, 3, 7)
    assert d.saved
    assert d.hass.config_entries.async_update_entry.call_args.kwargs["options"][TILES][
        0
    ]["presets"] == ["15", "50", "90"]


def test_energy_display_select_views_and_start(editor):
    d = editor
    assert b"Startansicht" in press(d, 22, 5, 6)
    press(d, 6, 8)
    assert d.draft["display"]["smart_home_energy_start"] == "flow"
    press(d, 9)
    assert d.draft["display"]["smart_home_energy_start"] == "overview"
    press(d, 7, 8)
    assert d.draft["display"]["smart_home_energy_start"] == "balance"
    assert b"Eine Ansicht behalten" in press(d, 10)
    assert d.draft["display"]["smart_home_energy_balance"]
    press(d, 3, 7)
    options = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert options["smart_home_energy_flow"] is False
    assert options["smart_home_energy_start"] == "balance"


def test_native_menu_swipes_between_banks(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "sensor.demo", State("sensor.demo", "1"))
        + b"+\n"
    )
    data += press(d, 22)
    serial = d.generation
    data += b"TOUCH 660 118 160 133\nSETTLE\n"
    data += press(d, 5)
    data += b"TOUCH 150 202 710 201\nSETTLE\n"
    out = subprocess.run(
        [binary, "--design-input"],
        input=data,
        capture_output=True,
        check=True,
        timeout=5,
    )
    assert out.stdout.splitlines() == [
        f"D {serial} 5".encode(),
        f"D {d.generation} 4".encode(),
    ]


def test_wall_map_options_use_the_form_labels(editor):
    """The wall editor names the map options as the Home Assistant form does."""

    import json
    from pathlib import Path

    d = editor
    press(d, 22, "6:Map")
    d.set_value(d.room, "card", "map")
    d.go(d.page_options)
    frame = d.render()
    root = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x/translations"
    labels = json.loads((root / f"{'de' if b'Zeiger' in frame or b'Helle Karte' in frame else 'en'}.json")
                        .read_text(encoding="utf-8"))["options"]["step"]["panel_card"]["data"]
    for key in ("tiles", "attribution"):
        assert labels[key].encode() in frame, labels[key]


@pytest.mark.parametrize("custom", [False, True])
def test_card_picker_prioritizes_common_controls(editor, custom):
    editor.hass.states.async_all.return_value.extend(
        State(key, "on")
        for key in (
            "light.desk",
            "cover.blind",
            "climate.hall",
            "media_player.radio",
            "camera.porch",
            "weather.home",
            "sensor.humidity",
        )
    )
    if custom:
        press(editor, 22, "6:Office")
    frame = press(editor, 25, 7)
    for index, title in enumerate(
        [
            "Kachel",
            "Licht",
            "Beschattung",
            "Thermostat",
            "Medienplayer",
            "Kamera",
            "Wettervorhersage",
            "Sensor",
        ],
        6,
    ):
        assert f"DESIGN {index}\t{title}\t".encode() in frame
    assert frame.count(b"DESIGN ICON ") == 8
    assert b"DESIGN ICON 0 86dbfa window" in frame
    assert b"DESIGN ICON 6 ffc869 partly" in frame
    # Only domains with an entity to choose are offered.
    assert b"Warmwasser" not in frame
    press(editor, 7)
    assert editor.domain == "light"


def pick_named(d, name):
    frame = d.render()
    while True:
        for line in frame.splitlines():
            if (
                line.startswith(b"DESIGN ")
                and line.partition(b"\t")[0].removeprefix(b"DESIGN ").isdigit()
                and line.partition(b"\t")[2].split(b"\t")[0] == name.encode()
            ):
                return press(d, int(line.split()[1]))
        assert 5 in d.actions, name
        frame = press(d, 5)


def test_map_from_card_picker_keeps_favorites(editor):
    d = editor
    person = State("person.demo", "home", {"latitude": 1, "longitude": 2})
    states = d.hass.states.async_all.return_value
    states.append(person)
    d.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    press(d, 25, 7)
    frame = pick_named(d, "Karte")
    assert not d.draft["rooms"]
    assert b"person.demo" in frame and b"light.lamp" not in frame
    press(d, 7)
    assert d.room["card"] == "map" and d.ids == ["person.demo"]
    assert d.draft["pages"]["favorites"] == ["light.lamp", "sensor.temp"]
    assert press(d, 3, 7) == b"DESIGN SAVED\n"


@pytest.mark.parametrize("remove", [(42,), (6, 11)])
def test_remove_last_map_marker_offers_page_removal(editor, remove):
    editor.entry.options[ROOMS] = [
        {
            "name": "Standorte",
            "card": "map",
            "entities": ["person.demo", "person.other"],
        }
    ]
    d = design.Design(editor.hass, editor.entry, True, design.labels(True))
    d.start(7)
    press(d, 42, 7)
    assert d.ids == ["person.other"]
    assert b"Seite entfernen? Standorte" in press(d, *remove)
    press(d, 6)
    assert d.ids == ["person.other"]
    press(d, *remove[-1:], 7)
    assert not d.draft["rooms"]
    press(d, 2)
    assert d.room["card"] == "map" and d.ids == ["person.other"]
    press(d, 42, 7)
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert not opts.get(ROOMS)
    assert opts[OPTION]["favorites"] == ["light.lamp", "sensor.temp"]


def test_native_choose_card_swipes(editor):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    d = editor
    data = (
        b"!D10000000000000:0:0060\nDESIGN ON\n"
        + design.tile(0, "sensor.demo", State("sensor.demo", "1"))
        + b"+\n"
    )
    data += press(d, 25, 7)
    serial = d.generation
    # Drag across an icon, then swipe back and forth between the same banks.
    data += b"TOUCH 64 345 67 120\nSETTLE\n"
    data += press(d, 5)
    data += b"TOUCH 520 156 524 330\nSETTLE\n"
    data += press(d, 4)
    data += b"TOUCH 510 192 386 187\nSETTLE\nTOUCH 660 118 286 160\nSETTLE\n"
    data += press(d, 5)
    data += b"TOUCH 150 202 710 201\nSETTLE\n"
    out = subprocess.run(
        [binary, "--design-input"],
        input=data,
        capture_output=True,
        check=True,
        timeout=5,
    )
    assert out.stdout.splitlines() == [
        f"D {serial} 5".encode(),
        f"D {serial + 1} 4".encode(),
        f"D {serial + 2} 5".encode(),
        f"D {d.generation} 4".encode(),
    ]


@pytest.mark.parametrize(
    "kind",
    [
        k
        for k in design.panel_boards.KINDS
        if k not in ("tiles", "date", "clock", "markdown")
    ],
)
def test_last_required_entity_can_remove_its_page(editor, kind):
    d = editor
    d.draft["rooms"] = [{"name": "Demo", "card": kind, "entities": ["sensor.temp"]}]
    d.start(7)
    assert b"Seite entfernen? Demo" in press(d, 42)
    press(d, 7)
    assert not d.draft["rooms"]
    press(d, 2)
    assert d.room["card"] == kind and d.ids == ["sensor.temp"]


def test_add_by_area_and_unassigned_in_one_undo(editor, registry, monkeypatch):
    from custom_components.bticino_c300x import panel_design_insert as insert

    d = editor
    registry["light.lamp"] = SimpleNamespace(
        domain="light", hidden_by=None, entity_category=None, area_id="office"
    )
    monkeypatch.setattr(
        insert.ar,
        "async_get",
        lambda h: SimpleNamespace(
            async_get_area=lambda area: SimpleNamespace(name="Office")
        ),
    )
    d.new_page("Test")
    d.render()
    frame = press(d, 25)
    assert b"Nach Karte" in frame and "Nach Entität".encode() in frame
    frame = press(d, 6)
    assert b"Office" in frame and b"Nicht zugewiesen" in frame
    frame = press(d, 8)
    assert b"light.lamp" in frame and b"sensor.temp" not in frame
    assert b"DESIGN SAMPLE 0" in press(d, 7)
    frame = press(d, 7)
    assert b"Office" not in frame and not d.ids
    frame = pick_named(d, "Nicht zugewiesen")
    assert b"sensor.temp" in frame
    frame = press(d, 7)
    assert b"(2)" in frame and b"Messanzeige" not in frame
    press(d, 6)
    assert d.ids == ["light.lamp", "sensor.temp"]
    press(d, 2)
    assert not d.ids


def test_suggested_cards_and_cancel(editor):
    d = editor
    d.new_page("Test")
    d.render()
    frame = press(d, 25, 6, "6:temp", 7)
    assert b"Messanzeige" in frame and not d.ids
    press(d, 0)
    assert not d.selected and not d.ids
    press(d, 7)
    pick_named(d, "Messanzeige")
    assert d.room["card"] == "gauge" and d.ids == ["sensor.temp"]
    assert press(d, 3, 7) == b"DESIGN SAVED\n"


@pytest.mark.parametrize("kind", design.panel_boards.KINDS[1:])
def test_add_page_card_from_catalog(editor, kind):
    d = editor
    states = d.hass.states.async_all.return_value
    states.append(State("person.demo", "home", {"latitude": 0, "longitude": 0}))
    states.append(State("image.background", "ok"))
    d.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    press(d, 25, 7)
    frame = pick_named(d, d.label("board", kind))
    if kind not in ("clock", "date", "markdown"):
        assert b"DESIGN LIST" in frame and not d.draft["rooms"]
        press(d, 7)
    assert d.room["card"] == kind
    if kind == "markdown":
        press(d, "6:Test")
    elif kind in ("picture-elements", "picture-glance"):
        press(d, "7:background", 7)
        assert d.room["settings"]["image"] == "image.background"
    elif kind == "conditional":
        press(d, 7, 6, "8:on")
        assert d.room["settings"]["entity"] == d.ids[0]
    if d.stack:
        press(d, 1)
    assert press(d, 3, 7) == b"DESIGN SAVED\n"


def test_wall_city_search_and_seconds(editor):
    editor.new_page("Tokyo")
    editor.set_value(editor.room, "card", "clock")
    editor.go(editor.page_options)
    pick_named(editor, "Sekunden anzeigen")
    pick_named(editor, "Zeitzone")
    press(editor, "6:tokyo")
    pick_named(editor, "Asia/Tokyo")
    assert editor.room["settings"] == {"seconds": True, "time_zone": "Asia/Tokyo"}
    assert press(editor, 1, 3, 7) == b"DESIGN SAVED\n"


@pytest.mark.parametrize(
    ("kind", "grid"),
    [
        ("vertical-stack", (1, 4)),
        ("horizontal-stack", (4, 1)),
        ("area", (2, 2)),
        ("grid", (3, 2)),
        ("conditional", (1, 6)),
        ("activity", (1, 6)),
        ("entities", (1, 6)),
        ("alert", (1, 6)),
        ("glance", (4, 2)),
        ("gauge", (4, 2)),
    ],
)
def test_board_preview_dimensions(editor, kind, grid):
    editor.new_page("Test")
    editor.room.update(card=kind, entities=[f"sensor.e{i}" for i in range(16)])
    frame = editor.render()
    assert editor.grid == grid
    assert f"DESIGN GRID {grid[0]} {grid[1]}\n".encode() in frame
    if grid == (1, 6):
        import os
        import subprocess
        from pathlib import Path

        dev = (
            Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
            / "build/9.6.1/host/c300x-panel-dev"
        )
        if not dev.is_file():
            pytest.skip("Build host panel first")
        assert subprocess.run(
            [dev, "--preview"],
            input=b"!D10000000000000:0:0060\nDESIGN ON\n" + frame + b"+\n",
            capture_output=True,
            check=True,
            timeout=5,
        ).stdout.startswith(b"P6")


def test_wall_mixed_stack_drag_remove_and_save(editor):
    editor.new_page("Dashboard")
    editor.room.update(
        card="vertical-stack",
        entities=["light.lamp", "sensor.temp"],
        settings={"clock": True, "children": {"sensor.temp": "history-graph"}},
    )
    editor.render()
    assert editor.grid == (1, 3)
    press(editor, "7 8")
    assert editor.ids == ["sensor.temp", "light.lamp"]
    press(editor, 42)
    assert not editor.clock_first
    press(editor, 2)
    assert editor.clock_first
    assert press(editor, 3, 7) == b"DESIGN SAVED\n"
    room = editor.hass.config_entries.async_update_entry.call_args.kwargs["options"][
        ROOMS
    ][0]
    assert room["settings"] == {
        "clock": True,
        "children": {"sensor.temp": "history-graph"},
    }


def test_wall_stack_entry_presentation(editor):
    editor.new_page("Hall")
    editor.room.update(card="grid", entities=["sensor.temp"], settings={})
    editor.go(editor.page_options)
    pick_named(editor, editor.entity_name("sensor.temp"))
    pick_named(editor, "Messinstrument")
    assert editor.room["settings"] == {"children": {"sensor.temp": "gauge"}}
    pick_named(editor, editor.entity_name("sensor.temp"))
    pick_named(editor, "Entität")
    assert editor.room["settings"] == {}
def test_wall_combines_page_conditions_without_changing_tiles(editor):
    d = editor
    d.new_page("Morning")
    d.room.update(
        card="conditional",
        entities=["light.lamp", "sensor.temp"],
        settings={"entity": "light.lamp", "state": "on"},
    )
    d.go(d.page_options)
    pick_named(d, "Bedingung hinzufügen")
    press(d, 6, 7, 7, 8, "8:20", 0)
    settings = d.room["settings"]
    assert settings["rules"] == [
        {"entity": "sensor.temp", "operator": "above", "value": "20"}
    ]
    assert d.draft["tiles"] == []
    assert press(d, 1, 3, 7) == b"DESIGN SAVED\n"


def test_replacing_a_condition_source_updates_every_reference(editor):
    editor.new_page("Readings")
    editor.room.update(
        card="conditional",
        entities=["sensor.temp", "sensor.other"],
        settings={
            "entity": "sensor.other",
            "above": "sensor.temp",
            "rules": [
                {"entity": "sensor.temp", "operator": "below", "value": "sensor.other"}
            ],
        },
    )
    editor.open_tile("sensor.temp")
    editor.replace_entity("light.lamp")
    opts = editor.room["settings"]
    assert opts["above"] == opts["rules"][0]["entity"] == "light.lamp"
    editor.detach("light.lamp")
    assert "entity" not in opts["rules"][0]
    with pytest.raises(ValueError):
        design.panel_boards.validate(editor.room, editor.ids)


@pytest.mark.parametrize("kind", ["clock", "date"])
def test_wall_time_page_never_swallows_tiles(editor, kind):
    editor.new_page("Time")
    editor.add("light.lamp")
    editor.set_value(editor.room, "card", kind)
    assert "card" not in editor.room
    editor.ids.clear()
    editor.set_value(editor.room, "card", kind)
    frame = editor.render()
    assert b"Einstellungen" in frame
    assert 25 not in editor.actions and not editor.can_add
    assert not editor.accepts(editor.page, "light.lamp")


def test_wall_heading(editor):
    press(editor, 25, 7)
    pick_named(editor, "Überschrift")
    press(editor, "6:Wohnzimmer")
    assert editor.room["settings"]["content"] == "# Wohnzimmer"
    assert press(editor, 3, 7) == b"DESIGN SAVED\n"


def test_wall_shortcut(editor):
    states = editor.hass.states.async_all.return_value
    states.append(State("switch.fan", "off"))
    editor.hass.states.get.side_effect = {s.entity_id: s for s in states}.get
    press(editor, 25, 7)
    pick_named(editor, "Kurzbefehl")
    press(editor, "6:fan", 7)
    assert editor.key == "switch.fan" and editor.view == editor.gestures
    assert editor.ids[-1] == "switch.fan"
    assert press(editor, 6, 8, 1, 3, 7) == b"DESIGN SAVED\n"
    assert editor.hass.config_entries.async_update_entry.call_args.kwargs["options"][
        TILES
    ] == [{"entity": "switch.fan", "tap_action": "toggle"}]


def test_wall_attribute_rule_saved_with_inclusive_limit(editor):
    editor.new_page("Lights")
    editor.room.update(card="entity-filter", entities=["light.lamp"], settings={})
    editor.go(editor.page_options)
    pick_named(editor, "Bedingung hinzufügen")
    pick_named(editor, "Vergleichen mit")
    pick_named(editor, "Helligkeit")
    pick_named(editor, "Vergleich")
    pick_named(editor, "Mindestens")
    press(editor, "7:120", 0)
    assert editor.room["settings"]["rules"] == [
        {"operator": "at_least", "value": "120", "attribute": "brightness"}
    ]
    assert press(editor, 1, 3, 7) == b"DESIGN SAVED\n"


def test_wall_visibility_attribute_can_be_removed(editor):
    editor.open_tile("light.lamp")
    pick_named(editor, "Sichtbarkeit")
    pick_named(editor, "Sichtbarkeit")
    pick_named(editor, "Zahlenbereich")
    pick_named(editor, "Vergleichen mit")
    pick_named(editor, "Helligkeit")
    assert editor.item("light.lamp")["visibility_attribute"] == "brightness"
    pick_named(editor, "Sichtbarkeit")
    pick_named(editor, "Immer")
    assert "visibility_attribute" not in editor.item("light.lamp")


def test_wall_glance_keeps_one_field_and_restores_defaults(editor):
    editor.new_page("Quick")
    editor.room.update(card="glance", entities=["light.lamp"], settings={})
    editor.go(editor.page_options)
    pick_named(editor, "Name anzeigen")
    pick_named(editor, "Zustand anzeigen")
    frame = pick_named(editor, "Symbol anzeigen")
    assert b"Ein Feld muss sichtbar bleiben" in frame
    assert editor.room["settings"] == {"show_name": False, "show_state": False}
    pick_named(editor, "Zustand anzeigen")
    pick_named(editor, "Name anzeigen")
    assert editor.room["settings"] == {}


def test_wall_weather_forecast_content(editor):
    editor.open_tile("weather.home")
    pick_named(editor, "Inhalt")
    pick_named(editor, "Vorhersagezeitraum")
    pick_named(editor, "Stündlich")
    pick_named(editor, "Temperatur runden")
    assert editor.item("weather.home") == {
        "entity": "weather.home",
        "forecast_type": "hourly",
        "round_temperature": True,
    }


def test_wall_content_visibility_roundtrip(editor):
    editor.open_tile("light.lamp")
    pick_named(editor, "Inhalt")
    pick_named(editor, "Name ausblenden")
    pick_named(editor, "Symbol ausblenden")
    assert editor.item("light.lamp") == {
        "entity": "light.lamp",
        "hide_name": True,
        "hide_icon": True,
    }


def test_sensor_graph_wall_options(editor):
    editor.draft["tiles"] = [{"entity": "sensor.temp", "features": "trend-graph"}]
    editor.open_tile("sensor.temp")
    pick_named(editor, "Funktionen")
    pick_named(editor, "Diagrammauflösung")
    pick_named(editor, "Alle 10 Minuten")
    assert editor.item("sensor.temp")["graph_detail"] == "fine"


def test_alarm_mode_wall_selection(editor):
    key = "alarm_control_panel.home"
    editor.draft["tiles"] = [{"entity": key, "features": "alarm-modes"}]
    editor.open_tile(key)
    pick_named(editor, "Funktionen")
    pick_named(editor, "Alarmmodi")
    pick_named(editor, "Nacht")
    assert "armed_night" not in editor.item(key)["alarm_modes"]
    pick_named(editor, "Nacht")
    assert "alarm_modes" not in editor.item(key)


def test_wall_gauge_add_change_remove(editor):
    key = "sensor.temp"
    editor.draft["tiles"] = [{"entity": key, "features": "bar-gauge"}]
    editor.open_tile(key)
    pick_named(editor, "Funktionen")
    pick_named(editor, "Farbgrenzen")
    press(editor, "6:20 #ffa600", "7:-5 blue")
    assert editor.item(key)["segments"] == [
        {"from": -5, "color": "#0000ff"},
        {"from": 20, "color": "#ffa600"},
    ]
    press(editor, "6:20 red")
    assert editor.item(key)["segments"][0]["from"] == -5
    press(editor, "6:30 green", "7:")
    assert editor.item(key)["segments"] == [{"from": 20, "color": "#ffa600"}]
    press(editor, "6:")
    assert "segments" not in editor.item(key)


def test_wall_choices_are_ordered_per_feature(editor):
    key = "climate.room"
    editor.hass.states.get.side_effect = {
        key: State(key, "heat", {"hvac_modes": ["heat", "cool"]})
    }.get
    editor.draft["tiles"] = [
        {
            "entity": key,
            "features": "climate-hvac-modes",
            "secondary": "climate-fan-modes",
            "second_choices": ["low"],
        }
    ]
    editor.open_tile(key)
    pick_named(editor, "Funktionen")
    pick_named(editor, "Auswahl für Zeile 1")
    pick_named(editor, "cool")
    pick_named(editor, "heat")
    assert editor.item(key)["first_choices"] == ["cool", "heat"]
    pick_named(editor, "cool")
    assert editor.item(key)["first_choices"] == ["heat"]
    assert editor.item(key)["second_choices"] == ["low"]
    pick_named(editor, "Alle verfügbaren")
    assert "first_choices" not in editor.item(key)
    editor.set_value(editor.item(key), "features", "none")
    assert "second_choices" not in editor.item(key)


def test_gauge_page_editor_preserves_labeled_bands(editor):
    with pytest.raises(ValueError, match="Select a custom page"):
        editor.page_options()
    editor.new_page("Battery")
    editor.room.update(card="gauge", entities=["sensor.temp"], settings={})
    editor.go(editor.page_options)
    pick_named(editor, "Zeiger")
    pick_named(editor, "Farbgrenzen")
    press(editor, "6:20 #ffa600 | Mittel")
    assert editor.room["settings"] == {
        "needle": True,
        "segments": [{"from": 20, "color": "#ffa600", "label": "Mittel"}],
    }
    assert editor.draft["tiles"] == []


def test_done_on_card_suggestions_keeps_the_chosen_entity(editor):
    d = editor
    d.hass.states.async_all.return_value.append(State("switch.alpha", "off"))
    press(d, 25, 6, "6:alpha", 7)
    assert d.view == d.suggestions_view and d.ids == ["light.lamp", "sensor.temp"]
    press(d, 1)
    assert d.ids == ["light.lamp", "sensor.temp", "switch.alpha"]
    assert press(d, 3, 7) == b"DESIGN SAVED\n"
    opts = d.hass.config_entries.async_update_entry.call_args.kwargs["options"]
    assert opts[OPTION]["favorites"] == ["light.lamp", "sensor.temp", "switch.alpha"]
