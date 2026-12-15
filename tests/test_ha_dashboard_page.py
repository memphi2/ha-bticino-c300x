"""Page 0, the HA dashboard page: a Home Assistant dashboard streamed onto the station display.

The page list starts with Page 0 where the agent can play a live stream. The
page is off by default; switched on, it is the display's only page, and the
page list hides the other pages without changing their settings. Home
Assistant names its stream to the agent like a camera tile's stream and gives
the display only the name, the still picture address and the optional touch
address.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x.config_flow_tiles import (
    tile_field_errors,
    tile_form,
)
from custom_components.bticino_c300x.const import (
    CONF_ACTIONS,
    CONF_AGENDA_PAGE,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_PAGES,
    CONF_DEVICE_UI_ENABLED,
    CONF_ENERGY_PAGE,
    CONF_HA_DASHBOARD_PAGE,
    CONF_LEAVE_HOME_PAGE,
    CONF_SITUATIONS_PAGE,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.dashboard import (
    async_dashboard_payload,
    async_status,
)
from custom_components.bticino_c300x.dashboard_entities import DASHBOARD_STATUS_PAGE
from custom_components.bticino_c300x.ha_dashboard_page import (
    HA_DASHBOARD_CAMERA,
    normalize_ha_dashboard_page,
    still_picture_url,
)
from custom_components.bticino_c300x.live_cameras import (
    async_sync_live_cameras,
    configured_live_cameras,
)
from tests.test_config_flow_helpers import _options_flow as _base_options_flow

ROOT = Path(__file__).resolve().parents[1]
STREAM = "rtsp://viewer:s3cr3t-pass@192.0.2.30:8554/dashboard"
STILL = "http://192.0.2.30:8080/dashboard.png"
TOUCH = "https://192.0.2.30:8566/touch"
LIVE = {"display": {"live_camera": True}}
ON = {"enabled": True, "stream_url": STREAM, "still_url": STILL}


@pytest.mark.parametrize("url", [
    STILL,
    "http://192.0.2.30/",
    "http://192.0.2.30/still.jpg?size=800x480",
    "http://192.0.2.30/" + "a" * (255 - len("http://192.0.2.30/")),
])
def test_a_still_address_the_display_can_load_is_kept_as_typed(url):
    assert still_picture_url(f" {url} ") == url


@pytest.mark.parametrize("url", [
    "",
    "https://192.0.2.30/still.png",
    "rtsp://192.0.2.30/still.png",
    "http://user:pass@192.0.2.30/still.png",
    "http://renderer.local/still.png",
    "http://192.0.2.30",
    "http://192.0.2.30:0/still.png",
    "http://192.0.2.30:70000/still.png",
    "http://192.0.2.30/still png",
    "http://192.0.2.30/" + "a" * 256,
])
def test_a_still_address_the_display_should_not_load_is_refused(url):
    with pytest.raises(ValueError):
        still_picture_url(url)


def test_the_saved_page_is_off_by_default_and_keeps_only_valid_addresses():
    assert normalize_ha_dashboard_page(None) == {"enabled": False}
    assert normalize_ha_dashboard_page({"enabled": "yes", "stream_url": f" {STREAM}"}) == {
        "enabled": False, "stream_url": STREAM,
    }
    assert normalize_ha_dashboard_page({
        **ON, "still_url": "http://pad.local/s", "touch_url": f"{TOUCH} ",
    }) == {"enabled": True, "stream_url": STREAM, "touch_url": TOUCH}


def _entry(capabilities: Any = None, **options: Any) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry", domain="bticino_c300x", state=ConfigEntryState.LOADED, title="Station",
        data={
            CONF_AGENT_HOST: "192.0.2.20", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
            CONF_VIDEO_ENABLED: False, CONF_DEVICE_UI_ENABLED: True, CONF_ACTIONS: {}, "shared_secret": "s3cret",
        },
        options={
            CONF_DASHBOARD_ENTITIES: ["light.hall"],
            CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {"light.hall": {"page": "Hall"}},
            CONF_DASHBOARD_PAGES: [{"name": DASHBOARD_STATUS_PAGE, "order": 1}, {"name": "Hall", "order": 2}],
            **options,
        },
        runtime_data=SimpleNamespace(
            capabilities=LIVE if capabilities is None else capabilities, agent_info={},
            display_image_base_url="http://192.0.2.10:8123",
        ),
    )


def _options_flow(entry: Any) -> Any:
    flow = _base_options_flow(entry)
    # HA caches the issue registry per (hashable) HomeAssistant instance.
    flow.hass = Mock(**vars(flow.hass), data={ir.DATA_REGISTRY: Mock()})
    return flow


def _step(flow: Any, step_id: str, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    return asyncio.run(getattr(flow, f"async_step_{step_id}")(user_input))


def _shown(form: dict[str, Any]) -> dict[str, Any]:
    shown = {}
    for field in form["data_schema"].schema:
        default = getattr(field, "default", None)
        shown[str(field)] = default() if callable(default) else (field.description or {}).get("suggested_value")
    return shown


def _saved(entry: SimpleNamespace, values: dict[str, Any]) -> dict[str, Any]:
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    _step(flow, "ha_dashboard_page")
    return _step(flow, "ha_dashboard_page", values)


def test_page_list_keeps_tile_pages_until_page_zero_is_enabled():
    entry = _entry()
    before = dict(entry.options)
    menu = _step(_options_flow(entry), "dashboard_page_list")
    assert "ha_dashboard_page" in menu["menu_options"]
    assert "page_1" in menu["menu_options"]
    assert entry.options == before


def test_the_page_list_starts_with_page_0_where_the_agent_plays_a_stream():
    pages = ["page_1", "page_2", "energy_page", "agenda_page", "leave_home_page", "situations_page", "page_new"]
    menu = _step(_options_flow(_entry()), "dashboard_page_list")
    assert menu["menu_options"] == ["ha_dashboard_page", *pages, "display"]
    for capabilities in ({}, {"display": {"live_camera": False}}, {"display": False}):
        flow = _options_flow(_entry(capabilities))
        menu = _step(flow, "dashboard_page_list")
        assert menu["menu_options"] == [*pages, "display"]
        # Nor does the page open there.
        assert _step(flow, "ha_dashboard_page")["step_id"] == "dashboard_page_list"


def test_page_0_is_off_by_default_and_has_its_switch_and_addresses_only():
    flow = _options_flow(_entry())
    _step(flow, "dashboard_page_list")
    form = _step(flow, "ha_dashboard_page")
    assert form["step_id"] == "ha_dashboard_page"
    assert _shown(form) == {"enabled": False, "stream_url": None, "still_url": None, "touch_url": None}


def test_page_0_is_saved_and_opens_again_with_its_addresses():
    entry = _entry()
    refused = _saved(entry, {**ON, "touch_url": TOUCH})
    assert refused["errors"] == {"touch_url": "dashboard_touch_unmanaged"}
    result = _saved(entry, {**ON, "stream_url": f" {STREAM} "})
    assert (result["type"], result["step_id"]) == ("menu", "dashboard_page_list")
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == ON
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    shown = _shown(_step(flow, "ha_dashboard_page"))
    assert shown == {**ON, "touch_url": None}
    # Home Assistant leaves an emptied field out of what it sends: the touch address goes.
    shown.pop("touch_url")
    _step(flow, "ha_dashboard_page", shown)
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == ON
    # Switched off, it keeps its addresses.
    _saved(entry, {**ON, "enabled": False})
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {**ON, "enabled": False}


@pytest.mark.parametrize(("values", "errors"), [
    ({**ON, "stream_url": "rtsp://renderer.local/x"}, {"stream_url": "invalid_live_camera_address"}),
    ({**ON, "still_url": "http://user:pw@192.0.2.30/s.png"}, {"still_url": "invalid_dashboard_still_address"}),
    ({**ON, "touch_url": "https://192.0.2.30/t"}, {"touch_url": "invalid_dashboard_touch_address"}),
    ({"enabled": True, "still_url": STILL}, {"stream_url": "ha_dashboard_address_missing"}),
    ({"enabled": True}, {"stream_url": "ha_dashboard_address_missing", "still_url": "ha_dashboard_address_missing"}),
    ({"enabled": False, "stream_url": "rtsp://renderer.local/x"}, {"stream_url": "invalid_live_camera_address"}),
])
def test_page_0_needs_valid_addresses_and_both_while_it_is_on(values, errors):
    entry = _entry()
    before = dict(entry.options)
    refused = _saved(entry, values)
    assert (refused["step_id"], refused["errors"]) == ("ha_dashboard_page", errors)
    # The form shows again what was sent.
    assert _shown(refused) == {"enabled": values["enabled"], **{
        key: values.get(key) or None for key in ("stream_url", "still_url", "touch_url")}}
    assert entry.options == before


def test_page_0_switched_off_needs_no_address():
    entry = _entry()
    _saved(entry, ON)
    result = _saved(entry, {"enabled": False})
    assert (result["step_id"], result.get("errors")) == ("dashboard_page_list", None)
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {"enabled": False}


def _special(position: int, **values: Any) -> dict[str, Any]:
    return {"enabled": True, "position": position, **values}


def _full_entry(capabilities: Any = None, **options: Any) -> SimpleNamespace:
    return _entry(capabilities, **{
        CONF_DASHBOARD_ENTITIES: ["light.hall", "light.desk"],
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {"light.hall": {"page": "Hall"}, "light.desk": {"page": "Office"}},
        CONF_DASHBOARD_PAGES: [
            {"name": DASHBOARD_STATUS_PAGE, "order": 1}, {"name": "Hall", "order": 2}, {"name": "Office", "order": 3},
        ],
        CONF_ENERGY_PAGE: _special(2, views=["now"]),
        CONF_AGENDA_PAGE: _special(4),
        CONF_LEAVE_HOME_PAGE: _special(5),
        CONF_SITUATIONS_PAGE: _special(7),
        **options,
    })


def test_while_page_0_is_on_the_other_pages_are_hidden_and_keep_their_settings():
    entry = _full_entry()
    # Saved once, every setting is in the options.
    _saved(entry, {"enabled": False, "still_url": STILL})
    shown_before = _step(_options_flow(entry), "dashboard_page_list")["menu_options"]
    assert shown_before == [
        "ha_dashboard_page", "page_1", "energy_page", "page_2", "agenda_page", "leave_home_page", "page_3",
        "situations_page", "page_new", "display",
    ]
    others = {key: value for key, value in entry.options.items() if key != CONF_HA_DASHBOARD_PAGE}
    result = _saved(entry, ON)
    assert result["menu_options"] == ["ha_dashboard_page", "display"]
    assert {key: value for key, value in entry.options.items() if key != CONF_HA_DASHBOARD_PAGE} == others
    # No page can be added meanwhile.
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    assert _step(flow, "page_new")["step_id"] == "dashboard_page_list"
    # Switched off again, the pages are back as they were.
    result = _saved(entry, {**ON, "enabled": False})
    assert result["menu_options"] == shown_before
    assert {key: value for key, value in entry.options.items() if key != CONF_HA_DASHBOARD_PAGE} == others


def _hass() -> SimpleNamespace:
    return SimpleNamespace(
        data={}, config=SimpleNamespace(language="en", units=SimpleNamespace(temperature_unit="C")),
        states=SimpleNamespace(get=lambda _entity_id: None),
    )


def _payload(entry: SimpleNamespace) -> tuple[list[dict[str, Any]], str]:
    payload = asyncio.run(async_dashboard_payload(_hass(), entry))
    return payload["data"]["pages"], json.dumps(payload)


def test_the_page_numbers_of_the_list_are_the_order_of_the_display():
    """Page N of the list is the display's page N: 1, 2, 3 ... without gaps after Page 0."""

    # The Energy page is left out here: without Home Assistant's Energy setup the display has none.
    entry = _full_entry(**{CONF_ENERGY_PAGE: {"enabled": False}})
    menu = _step(_options_flow(entry), "dashboard_page_list")
    placeholders = menu["description_placeholders"]
    numbers = {key: int(number) for key in menu["menu_options"]
               if (number := placeholders.get(f"{key}_position", "").strip())}
    assert list(numbers.values()) == [1, 2, 3, 4, 5, 6]
    assert list(numbers) == [key for key in menu["menu_options"] if key in numbers]
    # No entry of the list is a free place.
    assert all(placeholders.get(f"{key}_name") != " +" for key in menu["menu_options"])
    titles = [page.get("title") for page in _payload(entry)[0]]
    names = {"page_1": "C300X", "page_2": "Hall", "page_3": "Office", "agenda_page": "Agenda",
             "leave_home_page": "Leave home", "situations_page": "Situations"}
    assert {key: titles.index(names[key]) + 1 for key in numbers} == numbers
    assert len(titles) == len(numbers)


def test_page_0_is_the_only_page_the_display_gets_while_it_is_on():
    pages, payload = _payload(_full_entry(**{CONF_HA_DASHBOARD_PAGE: {**ON, "touch_url": TOUCH}}))
    assert pages == [{"title": "Home Assistant", "stream": {"camera": HA_DASHBOARD_CAMERA, "still": STILL,
                                                             "touch": TOUCH}}]
    assert "s3cr3t-pass" not in payload and "rtsp" not in payload and "viewer" not in payload
    # Off, or where the agent cannot play it, the display gets its pages as before.
    for entry in (_full_entry(**{CONF_HA_DASHBOARD_PAGE: {**ON, "enabled": False}}),
                  _full_entry({}, **{CONF_HA_DASHBOARD_PAGE: ON})):
        pages, payload = _payload(entry)
        assert pages[0]["title"] == "C300X" and "Home Assistant" not in [page.get("title") for page in pages]
        assert "ha_dashboard" not in payload and "192.0.2.30" not in payload


def test_page_0_alone_makes_the_dashboard_available():
    def available(capabilities: Any, page: dict[str, Any]) -> bool:
        entry = _entry(capabilities, **{CONF_DASHBOARD_ENTITIES: [], CONF_DASHBOARD_PAGES: [],
                                        CONF_HA_DASHBOARD_PAGE: page}, dashboard_status_page_enabled=False)
        return asyncio.run(async_status(_hass(), entry))["dashboard_available"]

    assert available(LIVE, ON) is True
    assert available({}, ON) is False
    assert available(LIVE, {**ON, "enabled": False}) is False


class _Agent:
    def __init__(self):
        self.known: dict[str, str] = {}
        self.posts: list[tuple[str, str]] = []

    async def async_live_cameras(self):
        return {"ok": True, "cameras": list(self.known)}

    async def async_set_live_camera(self, camera_id, url):
        self.posts.append((camera_id, url))
        if url:
            self.known[camera_id] = url
        else:
            self.known.pop(camera_id, None)
        return {"ok": True, "cameras": list(self.known)}


def test_the_stream_is_named_to_the_agent_before_the_camera_tiles():
    entry = _entry(**{
        CONF_DASHBOARD_ENTITIES: ["camera.door"],
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {"camera.door": {"live_url": "rtsp://192.0.2.40/door"}},
        CONF_HA_DASHBOARD_PAGE: ON,
    })
    assert configured_live_cameras(entry) == {HA_DASHBOARD_CAMERA: STREAM, "camera.door": "rtsp://192.0.2.40/door"}
    entry.runtime_data.api = agent = _Agent()
    asyncio.run(async_sync_live_cameras(None, entry))
    assert agent.posts == [(HA_DASHBOARD_CAMERA, STREAM), ("camera.door", "rtsp://192.0.2.40/door")]
    # Switched off, the agent no longer knows it.
    entry.options[CONF_HA_DASHBOARD_PAGE] = {**ON, "enabled": False}
    assert configured_live_cameras(entry) == {"camera.door": "rtsp://192.0.2.40/door"}


def test_paired_page_registers_both_addresses_but_qml_gets_only_the_local_picture():
    from unittest.mock import AsyncMock

    stream, still = "rtsps://192.0.2.31:9564/dash", "https://192.0.2.31:9567/still"
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: {**ON, "stream_url": stream, "still_url": still, "touch_url": TOUCH}})
    entry.runtime_data.api = agent = AsyncMock()
    agent.async_live_cameras.return_value = {"ok": True, "cameras": [], "paired_media": True}
    asyncio.run(async_sync_live_cameras(None, entry))
    agent.async_set_live_camera.assert_awaited_once_with(HA_DASHBOARD_CAMERA, stream, media_still=still)
    pages, payload = _payload(entry)
    assert pages[0]["stream"]["still"] == "http://127.0.0.1:8090/ui/livecam/dashboard-still"
    assert stream not in payload and still not in payload


def test_camera_tiles_and_page_0_share_the_agents_places():
    cameras = [f"camera.c{index}" for index in range(8)]
    tiles = {camera: {"page": "Hall", "live_url": "rtsp://192.0.2.40/x"} for camera in cameras}
    entry = _entry(**{CONF_DASHBOARD_ENTITIES: cameras, CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: tiles})
    assert _saved(entry, ON)["errors"] == {"base": "too_many_live_streams"}
    assert _saved(entry, {**ON, "enabled": False})["step_id"] == "dashboard_page_list"
    # The tiles step counts the page as well.
    settings = {**entry.options, CONF_HA_DASHBOARD_PAGE: ON}
    label = "Live stream address"
    for count, errors in ((7, {}), (8, {"base": "too_many_live_streams"})):
        form = tile_form({**settings, CONF_DASHBOARD_ENTITIES: cameras[:count]}, tiles, live_cameras=True)
        flow = SimpleNamespace(_tile_form=form, _dashboard_options=settings)
        fields = form.entity_fields({title: {label: "rtsp://192.0.2.40/x"} for title in form.sections})
        assert tile_field_errors(flow, fields) == errors


@pytest.mark.usefixtures("entity_ha_boundary")
def test_diagnostics_never_hold_a_stream_address():
    from test_diagnostics import _FakeEntry, _FakeHass

    from custom_components.bticino_c300x.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = _FakeEntry(options={CONF_HA_DASHBOARD_PAGE: ON})
    text = json.dumps(asyncio.run(async_get_config_entry_diagnostics(_FakeHass(), entry)), default=str)
    assert "192.0.2.30" not in text and "s3cr3t-pass" not in text and "viewer" not in text


def test_every_language_has_page_0_its_fields_and_the_errors():
    base = ROOT / "custom_components" / "bticino_c300x"
    labels = set()
    for path in (base / "strings.json", *sorted((base / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        steps = texts["options"]["step"]
        labels.add(label := steps["dashboard_page_list"]["menu_options"]["ha_dashboard_page"])
        assert " 0" in label and label == steps["ha_dashboard_page"]["title"], path.name
        assert steps["dashboard_page_list"]["menu_option_descriptions"]["ha_dashboard_page"], path.name
        assert " 0" in steps["dashboard_page_list"]["description"], path.name
        page = steps["ha_dashboard_page"]
        assert set(page["data"]) == set(page["data_description"]) == {"enabled", "stream_url", "still_url", "touch_url"}
        assert all(page["data_description"].values()), path.name
        assert "RTSP" in page["data_description"]["stream_url"] and "HTTP" in page["data_description"]["still_url"]
        errors = texts["options"]["error"]
        assert "`http:`" in errors["invalid_dashboard_still_address"], path.name
        assert "`https:`" in errors["invalid_dashboard_touch_address"], path.name
        for flow in ("config", "options"):
            assert "8" in texts[flow]["error"]["too_many_live_streams"], path.name
        assert " 0" in texts["options"]["error"]["ha_dashboard_address_missing"], path.name
    assert len(labels) == 5

def test_touch_repair_is_cleared_only_after_an_actual_page_save():
    entry = _entry()
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    _step(flow, "ha_dashboard_page")
    registry = flow.hass.data[ir.DATA_REGISTRY]
    assert _step(flow, "ha_dashboard_page", {**ON, "touch_url": TOUCH})["errors"]
    registry.async_delete.assert_not_called()
    assert _step(flow, "ha_dashboard_page", ON)["type"] == "menu"
    registry.async_delete.assert_called_once()
