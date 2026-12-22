"""Layout and permission checks for wall edits."""

from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x import panel_design_validation as editor


@pytest.fixture
def station():
    return SimpleNamespace(options={editor.OPTION: {"favorites": ["light.hall"]}})


@pytest.mark.parametrize(
    "changes",
    [
        {"smart_home_access": ["lock.front"]},
        {"tiles": [{"entity": "light.other", "name": "Not shown"}]},
        {"rooms": [{"name": "X", "entities": ["light.hall"], "columns": 5}]},
        {"rooms": [{"name": "X", "entities": ["light.hall", "light.hall"]}]},
    ],
)
def test_invalid_layout(station, changes):
    with pytest.raises(ValueError):
        editor.validate(
            station,
            {
                "pages": station.options[editor.OPTION],
                "rooms": [],
                "tiles": [],
                **changes,
            },
        )


def test_editor_preserves_existing_access_and_other_pages(station):
    entry = station
    room = {"name": "Door", "entities": ["lock.door"], "icon": "sofa", "position": 12}
    entry.options.update({editor.ACCESS: ["lock.door"], editor.ROOMS: [room]})
    with pytest.raises(ValueError):
        editor.validate(
            entry,
            {
                "pages": entry.options[editor.OPTION],
                "rooms": [dict(room, entities=["sensor.a"])],
                "tiles": [],
            },
        )
    changed = editor.validate(
        entry,
        {
            "pages": entry.options[editor.OPTION],
            "rooms": [dict(room, rows=2)],
            "tiles": [],
        },
    )
    assert changed[editor.ACCESS] == ["lock.door"]
    assert changed[editor.OPTION] == entry.options[editor.OPTION]
    assert "rows" not in entry.options[editor.ROOMS][0]


@pytest.mark.parametrize("setting", [editor.ALARM_ACTION, editor.ALARM_FAV])
def test_keep_alarm_target_while_shortcut_configured(station, setting):
    entry = station
    entry.options[setting] = True
    entry.options[editor.ROOMS] = [
        {"name": "Security", "entities": ["alarm_control_panel.home"]}
    ]
    with pytest.raises(ValueError):
        editor.validate(
            entry, {"pages": entry.options[editor.OPTION], "rooms": [], "tiles": []}
        )
    entry.options[editor.OPTION]["alarm"] = ["alarm_control_panel.home"]
    assert editor.ROOMS not in editor.validate(
        entry, {"pages": entry.options[editor.OPTION], "rooms": [], "tiles": []}
    )


@pytest.mark.parametrize(
    "pages",
    [
        {},
        {"unknown": []},
        {"lights": ["camera.door"]},
        {"cameras": [f"camera.unit{i}" for i in range(17)]},
        {"favorites": ["light.hall"] * 2},
    ],
)
def test_reject_invalid_page_changes(station, pages):
    entry = station
    with pytest.raises(ValueError):
        editor.validate(entry, {"pages": pages, "rooms": [], "tiles": []})


def test_shared_order_with_custom_page(station):
    entry = station
    order = editor.panel_pages.standard_order(["lights", "favorites"])
    draft = {
        "pages": {"favorites": ["light.hall"], "lights": ["light.bed"]},
        "rooms": [{"name": "Office", "entities": ["sensor.temp"], "position": 2}],
        "tiles": [],
        "order": order,
    }
    options = editor.validate(entry, draft)
    assert options[editor.ORDER] == order
    keys = list(editor.PAGES)
    tabs, _, _ = editor.panel_pages.navigation(
        options,
        {
            editor.panel_pages.first_slot(keys.index(k)): ids[0]
            for k, ids in draft["pages"].items()
        },
    )
    assert tabs == [keys.index("lights"), len(keys), keys.index("favorites")]
    for invalid in [order[:-1], ["lights"] * len(order), [None], "lights"]:
        with pytest.raises(ValueError):
            editor.validate(entry, {**draft, "order": invalid})
