"""The panel inside the entry: setup, options menu, reloads and diagnostics."""

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x import panel_session, runtime_manager
from custom_components.bticino_c300x.config_flow_panel import panel_offered
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_UI_ENABLED,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.diagnostics import _smart_home_diagnostics
from custom_components.bticino_c300x.panel_options import PANEL_OPTION_KEYS, wanted
from custom_components.bticino_c300x.runtime_manager import _entry_update_listener
from custom_components.bticino_c300x.smart_home import LISTEN, OPTION, RETURN_AFTER
from tests.test_config_flow_helpers import _options_flow, _options_menu_of


def _entry(*, panel: Any = None, options: dict[str, Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        data={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "token",
            CONF_VIDEO_ENABLED: True,
            CONF_DEVICE_UI_ENABLED: True,
        },
        options=dict(options or {}),
        runtime_data=SimpleNamespace(capabilities={}, smart_home=panel),
    )


def test_the_menu_offers_the_panel_only_where_it_runs():
    assert "panel_pages" not in _options_menu_of(_entry())
    assert "panel_pages" in _options_menu_of(_entry(panel=Mock()))
    assert "panel_pages" not in _options_menu_of(_entry(panel=Mock(), options={"display_mode": "qml"}))
    assert "panel_pages" in _options_menu_of(_entry(panel=Mock(), options={LISTEN: True}))
    assert not panel_offered(SimpleNamespace(runtime_data=None))


def test_the_smart_home_step_needs_the_panel():
    flow = _options_flow(_entry())
    flow.async_abort = lambda **kw: {"type": "abort", **kw}
    assert asyncio.run(flow.async_step_panel_pages()) == {
        "type": "abort",
        "reason": "panel_unavailable",
    }
    flow = _options_flow(_entry(panel=Mock(), options={LISTEN: True}))
    menu = asyncio.run(flow.async_step_display())
    assert menu["type"] == "menu" and menu["step_id"] == "display"
    assert menu["menu_options"] == [
        "display_mode",
        "panel_pages",
        "dashboard_alarm",
        "display_controls",
        "init",
    ]


def test_permissions_do_not_replace_a_concurrent_wall_edit():
    entry = _entry(panel=Mock(), options={OPTION: {"favorites": ["sensor.first"]}})
    flow = _options_flow(entry)
    flow.async_abort = lambda **kw: kw
    flow.hass.states = SimpleNamespace(get=lambda key: None)
    form = asyncio.run(flow.async_step_panel_pages())
    entry.options = {**entry.options, OPTION: {"favorites": ["sensor.second"]}}
    result = asyncio.run(flow.async_step_panel_pages(form["data_schema"]({})))
    assert result["reason"] == "panel_tiles_changed"
    assert entry.options[OPTION] == {"favorites": ["sensor.second"]}


def test_a_panel_save_keeps_other_options_changed_meanwhile():
    entry = _entry(panel=Mock(), options={"snapshot_width": 640, RETURN_AFTER: 60})
    flow = _options_flow(entry)
    flow._stage({LISTEN: True, OPTION: {"favorites": ["sensor.x"]}}, emptied=[RETURN_AFTER])
    # Another area of the same dialog saved in between.
    entry.options = {**entry.options, "snapshot_width": 800}
    flow._panel_save()
    assert entry.options == {
        "snapshot_width": 800,
        LISTEN: True,
        OPTION: {"favorites": ["sensor.x"]},
    }
    # The next area starts from what is stored now.
    assert flow._area_options == entry.options


def test_the_app_requires_at_least_one_page():
    entry = _entry(panel=Mock(), options={"display_mode": "app"})
    flow = _options_flow(entry)
    flow.hass.states = SimpleNamespace(get=lambda key: None)
    form = asyncio.run(
        flow.async_step_panel_pages(
            {"panel_visit_filter": "off"}
        )
    )
    assert form["errors"] == {"base": "panel_selection"}
    assert entry.options == {"display_mode": "app"}


def test_panel_options_never_reload_and_sync_only_a_changed_switch(monkeypatch):
    reloads: list[Any] = []

    async def reload(_hass: Any, updated: Any) -> None:
        reloads.append(updated)

    monkeypatch.setattr(runtime_manager, "_async_update_listener", reload)
    panel = Mock()
    entry = _entry(panel=panel)
    listener = _entry_update_listener(entry)  # type: ignore[arg-type]
    for key in sorted(PANEL_OPTION_KEYS):
        entry.options = {**entry.options, key: f"changed {key}"}
        asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == []
    panel.sync.assert_not_called()
    # Each change wakes an open panel, which then ends itself.
    assert panel.refresh.call_count == len(PANEL_OPTION_KEYS)
    entry.options = {"smart_home_visitors": False}
    asyncio.run(listener(None, entry))
    panel.sync.assert_called_once_with()
    entry.options = {OPTION: {"favorites": ["sensor.one"]}}
    asyncio.run(listener(None, entry))
    assert panel.sync.call_count == 2
    entry.options = {OPTION: {"favorites": ["sensor.two"]}}
    asyncio.run(listener(None, entry))
    assert panel.sync.call_count == 2
    entry.options = {**entry.options, "snapshot_width": 640}
    asyncio.run(listener(None, entry))  # type: ignore[arg-type]
    assert reloads == [entry]


@pytest.mark.parametrize(
    "capabilities,present,expected",
    [({"smart_home_panel": True}, True, True), ({}, True, False), ({"smart_home_panel": True}, False, False)],
)
def test_setup_needs_the_capability_and_the_packaged_binary(
    monkeypatch, capabilities, present, expected
):
    async def run():
        sync = Mock()
        monkeypatch.setattr(panel_session.PanelSession, "sync", sync)
        hass = SimpleNamespace(
            async_add_executor_job=AsyncMock(return_value=present), is_stopping=False
        )
        unload = Mock()
        entry = SimpleNamespace(
            entry_id="entry-1",
            options={},
            runtime_data=SimpleNamespace(
                api=Mock(), capabilities=capabilities, smart_home=None
            ),
            async_on_unload=unload,
        )
        panel = await panel_session.async_setup_panel(hass, entry)
        assert (panel is not None) is expected
        assert entry.runtime_data.smart_home is panel
        assert sync.call_count == int(expected)
        if expected:
            unload.assert_called_once_with(panel.stop)

    asyncio.run(run())


@pytest.mark.parametrize("old_mode", [None, "qml", "renderer", "app", "off"])
def test_upgrade_moves_only_active_qml_once_when_app_becomes_available(monkeypatch, old_mode):
    from custom_components.bticino_c300x import async_migrate_entry
    from custom_components.bticino_c300x.const import (
        CONF_DISPLAY_SETTING_PENDING,
        CONF_PANEL_UPGRADE_PENDING,
    )
    from custom_components.bticino_c300x.panel_pages import ROOMS, layout
    from custom_components.bticino_c300x.smart_home import VISITORS

    entry = _entry(options={"dashboard_visitors": False, "dashboard_pages": [{"name": "Office"}]})
    entry.minor_version = 4
    entry.version = 2
    entry.async_on_unload = Mock()
    if old_mode == "off":
        entry.options[CONF_DEVICE_UI_ENABLED] = False
    elif old_mode:
        entry.options["display_mode"] = old_mode
    before = dict(entry.options)
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=lambda e, **kw: vars(e).update(kw)),
        async_add_executor_job=AsyncMock(return_value=True), is_stopping=False,
    )
    monkeypatch.setattr(panel_session.PanelSession, "sync", Mock())
    assert asyncio.run(async_migrate_entry(hass, entry))
    assert entry.minor_version == 5
    assert asyncio.run(panel_session.async_setup_panel(hass, entry)) is None
    assert entry.options == before
    entry.runtime_data.capabilities = {"smart_home_panel": True}
    assert asyncio.run(panel_session.async_setup_panel(hass, entry))
    assert CONF_PANEL_UPGRADE_PENDING not in entry.data
    if old_mode is not None:
        assert entry.options == before
        assert CONF_DISPLAY_SETTING_PENDING not in entry.data
        return
    assert entry.options["display_mode"] == "app" and entry.options[LISTEN]
    assert entry.options[VISITORS] is False and entry.data[CONF_DISPLAY_SETTING_PENDING]
    assert entry.options["dashboard_pages"] == before["dashboard_pages"]
    assert layout(entry.options) and entry.options[ROOMS][0]["entities"] == []
    assert wanted(entry)
    entry.options.update(display_mode="qml", smart_home_favourite=False)
    assert asyncio.run(async_migrate_entry(hass, entry))
    assert asyncio.run(panel_session.async_setup_panel(hass, entry))
    assert entry.options["display_mode"] == "qml"


def test_diagnostics_report_how_the_window_ended_without_entities():
    assert _smart_home_diagnostics(SimpleNamespace(smart_home=None)) is None
    panel = SimpleNamespace(
        enabled=True,
        task=None,
        failures=2,
        last_exit="station_video_busy",
        last_seconds=12,
        last_camera={"source": "camera", "end": "navigation"},
        last_heartbeat=None,
    )
    report = _smart_home_diagnostics(SimpleNamespace(smart_home=panel))
    assert report == {
        "enabled": True,
        "open": False,
        "failures": 2,
        "last_exit": "station_video_busy",
        "last_seconds": 12,
        "camera": {"source": "camera", "end": "navigation"},
    }

def test_upgrade_shows_the_panel_visitor_page_unless_visits_were_switched_off(monkeypatch):
    from custom_components.bticino_c300x.const import CONF_PANEL_UPGRADE_PENDING
    from custom_components.bticino_c300x.panel_upgrade import migrate_panel_options
    from custom_components.bticino_c300x.smart_home import VISITORS

    for previous, expected in (({}, True), ({"dashboard_visitors": False}, False)):
        entry = _entry(options={CONF_DEVICE_UI_ENABLED: True, **previous})
        entry.data = {CONF_PANEL_UPGRADE_PENDING: True}
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=lambda e, **kw: vars(e).update(kw)))
        migrate_panel_options(hass, entry)
        assert entry.options["display_mode"] == "app"
        assert entry.options[VISITORS] is expected


def test_upgrade_brings_the_qml_pages_into_the_app():
    from custom_components.bticino_c300x.const import CONF_PANEL_UPGRADE_PENDING
    from custom_components.bticino_c300x.panel_pages import ROOMS
    from custom_components.bticino_c300x.panel_upgrade import migrate_panel_options

    entry = _entry(options={
        CONF_DEVICE_UI_ENABLED: True,
        "dashboard_entities": ["light.hall", "sensor.porch", "switch.pump", "light.desk", "media_player.radio"],
        "dashboard_pages": [{"name": "C300X"}, {"name": "Garden"}, {"name": "Study"}],
        "dashboard_entity_display_overrides": {
            "switch.pump": {"page": "Garden"},
            "light.desk": {"page": "Study"},
            "media_player.radio": {"page": "Study"},
        },
    })
    entry.data = {CONF_PANEL_UPGRADE_PENDING: True}
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=lambda e, **kw: vars(e).update(kw)))
    migrate_panel_options(hass, entry)
    assert entry.options["display_mode"] == "app"
    assert entry.options[OPTION] == {"favorites": ["light.hall", "sensor.porch"]}
    assert entry.options[ROOMS] == [
        {"name": "Garden", "entities": ["switch.pump"]},
        {"name": "Study", "entities": ["light.desk", "media_player.radio"]},
    ]


def test_an_app_left_empty_by_4_0_0_gets_the_qml_pages_once():
    from custom_components.bticino_c300x.panel_pages import ROOMS
    from custom_components.bticino_c300x.panel_upgrade import bring_qml_pages

    entry = _entry(options={
        CONF_DEVICE_UI_ENABLED: True,
        "display_mode": "app",
        ROOMS: [{"name": "Smart Home", "position": 6, "icon": "sofa", "entities": []}],
        "dashboard_entities": ["light.hall", "switch.pump"],
        "dashboard_pages": [{"name": "Garden"}],
        "dashboard_entity_display_overrides": {"switch.pump": {"page": "Garden"}},
    })
    updates = []

    def update(e, **kw):
        updates.append(kw)
        vars(e).update(kw)

    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update))
    bring_qml_pages(hass, entry)
    assert entry.options[OPTION] == {"favorites": ["light.hall"]}
    assert entry.options[ROOMS] == [{"name": "Garden", "entities": ["switch.pump"]}]
    # Pages of its own are never replaced.
    bring_qml_pages(hass, entry)
    assert len(updates) == 1


def test_qml_pages_beyond_the_app_limit_join_the_last_page():
    from custom_components.bticino_c300x.config_flow_display_mode import _qml_pages
    from custom_components.bticino_c300x.panel_pages import LIMIT, ROOMS, layout

    names = ["Ground floor living room", *(f"Room {i}" for i in range(2, 7))]
    entities = [f"light.lamp_{i}" for i in range(len(names))] + ["sensor.porch"]
    entry = _entry(options={
        "dashboard_entities": entities,
        "dashboard_pages": [{"name": n} for n in names],
        "dashboard_entity_display_overrides": {e: {"page": n} for e, n in zip(entities, names, strict=False)},
    })
    pages = _qml_pages(entry)
    rooms = pages[ROOMS]
    assert len(rooms) == LIMIT
    assert rooms[0]["name"] == "Ground floor living ro"
    assert rooms[-1]["entities"] == ["light.lamp_4", "light.lamp_5"]
    assert pages[OPTION] == {"favorites": ["sensor.porch"]}
    layout({ROOMS: rooms})


def test_upgrade_keeps_display_pages_chosen_before_the_app_arrived(monkeypatch):
    from custom_components.bticino_c300x import async_migrate_entry
    from custom_components.bticino_c300x.const import (
        CONF_DISPLAY_SETTING_PENDING,
        CONF_PANEL_UPGRADE_PENDING,
    )

    entry = _entry(options={"dashboard_pages": [{"name": "Office"}]})
    entry.minor_version = 4
    entry.version = 2
    entry.async_on_unload = Mock()
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=lambda e, **kw: vars(e).update(kw)),
        async_add_executor_job=AsyncMock(return_value=True), is_stopping=False,
    )
    monkeypatch.setattr(panel_session.PanelSession, "sync", Mock())
    assert asyncio.run(async_migrate_entry(hass, entry))
    assert entry.data[CONF_PANEL_UPGRADE_PENDING]
    entry.options = {**entry.options, "display_mode": "qml"}
    chosen = dict(entry.options)
    entry.runtime_data.capabilities = {"smart_home_panel": True}
    assert asyncio.run(panel_session.async_setup_panel(hass, entry))
    assert CONF_PANEL_UPGRADE_PENDING not in entry.data
    assert CONF_DISPLAY_SETTING_PENDING not in entry.data
    assert entry.options == chosen
