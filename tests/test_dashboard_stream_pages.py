"""HA dashboard pages: a Home Assistant dashboard streamed onto the station display.

A page of your own can show the stream of a renderer outside the station
instead of tiles. Home Assistant offers the page where the agent can play a
live stream, names the stream to the agent like a camera tile's stream and
gives the display only the name, the still picture address and the optional
touch address.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.bticino_c300x.config_flow_dashboard_pages import (
    dashboard_pages_input,
    dashboard_pages_schema,
)
from custom_components.bticino_c300x.config_flow_tiles import (
    tile_field_errors,
    tile_form,
)
from custom_components.bticino_c300x.const import (
    CONF_ACTIONS,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_PAGES,
    CONF_DEVICE_UI_ENABLED,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.dashboard import (
    async_dashboard_payload,
    async_status,
)
from custom_components.bticino_c300x.dashboard_entities import (
    DASHBOARD_STATUS_PAGE,
    normalize_dashboard_pages,
)
from custom_components.bticino_c300x.dashboard_stream_pages import (
    still_picture_url,
    stream_page_camera_id,
)
from custom_components.bticino_c300x.live_cameras import (
    async_sync_live_cameras,
    configured_live_cameras,
)
from tests.test_config_flow_helpers import _options_flow

ROOT = Path(__file__).resolve().parents[1]
STREAM = "rtsp://viewer:s3cr3t-pass@192.0.2.30:8554/dashboard"
STILL = "http://192.0.2.30:8080/dashboard.png"
TOUCH = "http://192.0.2.30:8080/touch"
LIVE = {"display": {"live_camera": True}}
GARDEN = {"name": "Garden", "stream_url": STREAM, "still_url": STILL}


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
    "http://192.0.2.30:65536/still.png",
    "http://192.0.2.300/still.png",
    "http://192.0.2.30/a b.png",
    'http://192.0.2.30/"a".png',
    "http://192.0.2.30/" + "a" * 256,
])
def test_a_still_address_the_display_should_not_load_is_refused(url):
    with pytest.raises(ValueError):
        still_picture_url(url)


def test_a_page_keeps_both_addresses_or_none():
    pages = normalize_dashboard_pages([
        {"name": "Garden", "order": 2, "stream_url": f" {STREAM}", "still_url": STILL},
        {"name": "Half", "order": 3, "stream_url": STREAM},
        {"name": "Bad", "order": 4, "stream_url": "rtsp://renderer.local/x", "still_url": STILL},
        {"name": "Touch", "order": 5, "stream_url": STREAM, "still_url": STILL, "touch_url": f"{TOUCH} "},
        {"name": "Empty touch", "order": 6, "stream_url": STREAM, "still_url": STILL, "touch_url": ""},
        {"name": "Bad touch", "order": 7, "stream_url": STREAM, "still_url": STILL, "touch_url": "http://pad.local/t"},
        {"name": "Touch only", "order": 8, "touch_url": TOUCH},
    ])
    assert pages == (
        {"name": "Garden", "order": 2, "stream_url": STREAM, "still_url": STILL},
        {"name": "Half", "order": 3},
        {"name": "Bad", "order": 4},
        {"name": "Touch", "order": 5, "stream_url": STREAM, "still_url": STILL, "touch_url": TOUCH},
        {"name": "Empty touch", "order": 6, "stream_url": STREAM, "still_url": STILL},
        {"name": "Bad touch", "order": 7},
        {"name": "Touch only", "order": 8},
    )
    with pytest.raises(ValueError):
        normalize_dashboard_pages([{"name": "Half", "stream_url": STREAM}], strict=True)
    with pytest.raises(ValueError):
        normalize_dashboard_pages([{**GARDEN, "touch_url": "http://u:p@192.0.2.30/t"}], strict=True)


def _entry(capabilities: Any = None, **options: Any) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry", domain="bticino_c300x", state=ConfigEntryState.LOADED,
        data={
            CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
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


def _step(flow: Any, step_id: str, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    return asyncio.run(getattr(flow, f"async_step_{step_id}")(user_input))


def _fields(form: dict[str, Any]) -> dict[str, list[str]]:
    return {str(key): [str(field) for field in value.schema.schema] for key, value in form["data_schema"].schema.items()}


def _added(entry: SimpleNamespace, values: dict[str, Any]) -> dict[str, Any]:
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    form = _step(flow, "page_new_stream")
    (key,) = _fields(form)
    return _step(flow, "dashboard_pages", {key: values})


def test_the_page_list_offers_an_ha_dashboard_page_where_the_agent_plays_a_stream():
    menu = _step(_options_flow(_entry()), "dashboard_page_list")
    assert menu["menu_options"][-3:] == ["page_new", "page_new_stream", "display"]
    for capabilities in ({}, {"display": {"live_camera": False}}, {"display": False}):
        menu = _step(_options_flow(_entry(capabilities)), "dashboard_page_list")
        assert "page_new_stream" not in menu["menu_options"]
        assert menu["menu_options"][-2:] == ["page_new", "display"]


def test_an_ha_dashboard_page_has_its_addresses_and_a_page_of_tiles_its_entities():
    flow = _options_flow(_entry())
    _step(flow, "dashboard_page_list")
    assert _fields(_step(flow, "page_new_stream")) == {"page_3": ["name", "position", "stream_url", "still_url", "touch_url"]}
    assert _fields(_step(flow, "page_new")) == {"page_3": ["name", "position", "entities"]}
    assert _fields(_step(flow, "page_2")) == {"page_2": ["name", "position", "entities"]}
    # Where the agent cannot play the stream, a page is the page it always was.
    flow = _options_flow(_entry({}))
    _step(flow, "dashboard_page_list")
    assert _fields(_step(flow, "page_2")) == {"page_2": ["name", "position", "entities"]}


def test_an_added_ha_dashboard_page_is_saved_and_opens_with_its_addresses():
    entry = _entry()
    result = _added(entry, {"name": "Garden", "position": 1, "stream_url": f" {STREAM} ", "still_url": STILL})
    assert (result["type"], result["step_id"]) == ("menu", "dashboard_page_list")
    assert entry.options[CONF_DASHBOARD_PAGES] == [
        {"name": "Garden", "order": 1, "stream_url": STREAM, "still_url": STILL},
        {"name": DASHBOARD_STATUS_PAGE, "order": 2}, {"name": "Hall", "order": 3},
    ]
    # It is numbered like every page the display shows, and opens as what it is.
    assert result["menu_options"][:3] == ["page_2", "page_1", "page_3"]
    assert result["description_placeholders"]["page_2_position"] == " 1"
    assert result["description_placeholders"]["page_2_name"] == ": Garden"
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    form = _step(flow, "page_2")
    assert _fields(form) == {"page_2": ["name", "position", "stream_url", "still_url", "touch_url"]}
    shown = {str(field): (field.description or {}).get("suggested_value")
             for field in form["data_schema"].schema["page_2"].schema.schema}
    assert shown == {"name": "Garden", "position": 1, "stream_url": STREAM, "still_url": STILL, "touch_url": None}
    # Home Assistant leaves an empty field out of what it sends.
    shown.pop("touch_url")
    # Sent as it opens, it changes nothing; another page saved keeps it.
    before = dict(entry.options)
    _step(flow, "dashboard_pages", {"page_2": shown})
    assert entry.options == before
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    assert _fields(_step(flow, "page_3")) == {"page_3": ["name", "position", "entities"]}
    _step(flow, "dashboard_pages", {"page_3": {"name": "Hall", "position": 3, "entities": ["light.hall", "light.desk"]}})
    assert entry.options[CONF_DASHBOARD_PAGES][0] == {"name": "Garden", "order": 1, "stream_url": STREAM, "still_url": STILL}


@pytest.mark.parametrize(("values", "error"), [
    ({"name": "Garden", "stream_url": "rtsp://renderer.local/x", "still_url": STILL}, "invalid_live_camera_address"),
    ({"name": "Garden", "still_url": STILL}, "invalid_live_camera_address"),
    ({"name": "Garden", "stream_url": STREAM, "still_url": "http://user:pw@192.0.2.30/s.png"},
     "invalid_dashboard_still_address"),
    ({"name": "Garden", "stream_url": STREAM}, "invalid_dashboard_still_address"),
    ({"stream_url": STREAM, "still_url": STILL}, "dashboard_stream_page_name_missing"),
    ({**GARDEN, "touch_url": "http://user:pw@192.0.2.30/t"}, "invalid_dashboard_touch_address"),
    ({**GARDEN, "touch_url": "https://192.0.2.30/t"}, "invalid_dashboard_touch_address"),
    ({"name": "Garden", "touch_url": TOUCH}, "invalid_live_camera_address"),
])
def test_an_ha_dashboard_page_needs_a_name_and_both_addresses(values, error):
    entry = _entry()
    before = dict(entry.options)
    refused = _added(entry, values)
    assert (refused["step_id"], refused["errors"]) == ("dashboard_pages", {"page_3": error})
    assert list(_fields(refused)) == ["page_3"]
    assert entry.options == before


def test_at_most_two_ha_dashboard_pages():
    entry = _entry()
    _added(entry, GARDEN)
    result = _added(entry, {**GARDEN, "name": "Energy"})
    assert result["step_id"] == "dashboard_page_list"
    assert "page_new_stream" not in result["menu_options"] and "page_new" in result["menu_options"]
    assert _step(_options_flow(entry), "page_new_stream")["step_id"] == "dashboard_page_list"
    # Even a page of tiles cannot be turned into a third one.
    settings = dict(entry.options)
    posted = {f"page_{slot}": values for slot, values in enumerate(
        ({}, {"name": "Hall"}, GARDEN, {**GARDEN, "name": "Energy"}, {**GARDEN, "name": "Third"}), 1)}
    _settings, errors = dashboard_pages_input(settings, posted, live_pages=True)
    assert errors == {"page_5": "too_many_dashboard_stream_pages"}


def test_camera_tiles_and_ha_dashboard_pages_share_the_agents_places():
    cameras = [f"camera.c{index}" for index in range(7)]
    tiles = {camera: {"page": "Hall", "live_url": "rtsp://192.0.2.40/x"} for camera in cameras}
    entry = _entry(**{CONF_DASHBOARD_ENTITIES: cameras, CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: tiles})
    _added(entry, GARDEN)
    refused = _added(entry, {**GARDEN, "name": "Energy"})
    assert refused["errors"] == {"page_4": "too_many_live_streams"}
    # The tiles step counts the pages as well.
    settings = dict(entry.options)
    form = tile_form(settings, tiles, live_cameras=True)
    flow = SimpleNamespace(_tile_form=form, _dashboard_options=settings)
    label = "Live stream address"
    fields = form.entity_fields({title: {label: "rtsp://192.0.2.40/x"} for title in form.sections})
    assert tile_field_errors(flow, fields) == {}
    eight = [*cameras, "camera.c7"]
    form = tile_form({**settings, CONF_DASHBOARD_ENTITIES: eight}, tiles, live_cameras=True)
    flow = SimpleNamespace(_tile_form=form, _dashboard_options=settings)
    fields = form.entity_fields({title: {label: "rtsp://192.0.2.40/x"} for title in form.sections})
    assert tile_field_errors(flow, fields) == {"base": "too_many_live_streams"}


def test_a_form_without_the_addresses_keeps_them():
    """The setup and reconfigure forms have no addresses; the page keeps them."""

    saved = {CONF_DASHBOARD_PAGES: [{"name": DASHBOARD_STATUS_PAGE, "order": 1}, {**GARDEN, "order": 2}]}
    schema = dashboard_pages_schema(saved)
    assert "stream_url" not in [str(field) for field in schema.schema["page_2"].schema.schema]
    result, errors = dashboard_pages_input(saved, {"page_1": {}, "page_2": {"name": "Garten", "position": 1}})
    assert errors == {}
    assert result[CONF_DASHBOARD_PAGES][1] == {"name": "Garten", "order": 2, "stream_url": STREAM, "still_url": STILL}
    # An emptied form section removes nothing it cannot show: the page needs its name.
    _result, errors = dashboard_pages_input(saved, {"page_1": {}, "page_2": {}})
    assert errors == {"page_2": "dashboard_stream_page_name_missing"}


def _hass() -> SimpleNamespace:
    return SimpleNamespace(
        data={}, config=SimpleNamespace(language="en", units=SimpleNamespace(temperature_unit="C")),
        states=SimpleNamespace(get=lambda _entity_id: None),
    )


def _pages(entry: SimpleNamespace) -> tuple[list[dict[str, Any]], str]:
    payload = asyncio.run(async_dashboard_payload(_hass(), entry))
    return payload["data"]["pages"], json.dumps(payload)


def test_the_display_gets_the_streams_name_and_the_still_but_never_the_stream_address():
    pages = [{"name": DASHBOARD_STATUS_PAGE, "order": 1}, {**GARDEN, "order": 2}, {"name": "Hall", "order": 3}]
    shown, payload = _pages(_entry(**{CONF_DASHBOARD_PAGES: pages}))
    assert [page["title"] for page in shown] == ["C300X", "Garden", "Hall"]
    assert shown[1] == {"title": "Garden", "stream": {"camera": stream_page_camera_id("Garden"), "still": STILL}}
    assert stream_page_camera_id("Garden").startswith("ha_dashboard.")
    assert "s3cr3t-pass" not in payload and "rtsp" not in payload and "viewer" not in payload
    # A touch address goes to the display: it is where the display sends the touches.
    touched = [pages[0], {**GARDEN, "order": 2, "touch_url": TOUCH}]
    shown, _payload = _pages(_entry(**{CONF_DASHBOARD_PAGES: touched}))
    assert shown[1]["stream"] == {"camera": stream_page_camera_id("Garden"), "still": STILL, "touch": TOUCH}
    # Where the agent cannot play it, the page is not there at all.
    for capabilities in ({}, {"display": {"live_camera": False}}):
        shown, payload = _pages(_entry(capabilities, **{CONF_DASHBOARD_PAGES: pages}))
        assert [page["title"] for page in shown] == ["C300X", "Hall"]
        assert "ha_dashboard" not in payload and "192.0.2.30" not in payload


def test_an_ha_dashboard_page_alone_makes_the_dashboard_available():
    def available(capabilities: Any, pages: list[dict[str, Any]]) -> bool:
        entry = _entry(capabilities, **{CONF_DASHBOARD_ENTITIES: [], CONF_DASHBOARD_PAGES: pages},
                       dashboard_status_page_enabled=False)
        entry.title = "Station"
        return asyncio.run(async_status(_hass(), entry))["dashboard_available"]

    assert available(LIVE, [{**GARDEN, "order": 1}]) is True
    assert available({}, [{**GARDEN, "order": 1}]) is False
    assert available(LIVE, [{"name": "Garden", "order": 1}]) is False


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
        CONF_DASHBOARD_PAGES: [{**GARDEN, "order": 1}],
    })
    camera = stream_page_camera_id("Garden")
    assert configured_live_cameras(entry) == {camera: STREAM, "camera.door": "rtsp://192.0.2.40/door"}
    entry.runtime_data.api = agent = _Agent()
    asyncio.run(async_sync_live_cameras(None, entry))
    assert agent.posts == [(camera, STREAM), ("camera.door", "rtsp://192.0.2.40/door")]


@pytest.mark.usefixtures("entity_ha_boundary")
def test_diagnostics_never_hold_a_stream_address():
    from test_diagnostics import _FakeEntry, _FakeHass

    from custom_components.bticino_c300x.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = _FakeEntry(options={CONF_DASHBOARD_PAGES: [{**GARDEN, "order": 1}]})
    text = json.dumps(asyncio.run(async_get_config_entry_diagnostics(_FakeHass(), entry)), default=str)
    assert "192.0.2.30" not in text and "s3cr3t-pass" not in text and "viewer" not in text


def test_every_language_has_the_page_entry_the_fields_and_the_errors():
    base = ROOT / "custom_components" / "bticino_c300x"
    labels = set()
    for path in (base / "strings.json", *sorted((base / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        steps = texts["options"]["step"]
        labels.add(steps["dashboard_page_list"]["menu_options"]["page_new_stream"])
        assert steps["dashboard_page_list"]["menu_option_descriptions"]["page_new_stream"], path.name
        for slot in range(2, 9):
            section = steps["dashboard_pages"]["sections"][f"page_{slot}"]
            assert {"stream_url", "still_url", "touch_url"} <= set(section["data"]) & set(section["data_description"]), path.name
            assert "JSON" in section["data_description"]["touch_url"], path.name
            assert "RTSP" in section["data_description"]["stream_url"] and "HTTP" in section["data_description"]["still_url"]
        for flow in ("config", "options"):
            errors = texts[flow]["error"]
            assert "`http:`" in errors["invalid_dashboard_still_address"], path.name
            assert "`http:`" in errors["invalid_dashboard_touch_address"], path.name
            assert "2" in errors["too_many_dashboard_stream_pages"] and "8" in errors["too_many_live_streams"], path.name
            assert errors["dashboard_stream_page_name_missing"], path.name
    assert len(labels) == 5


def test_a_touch_address_is_saved_shown_again_and_removed_when_emptied():
    entry = _entry()
    _added(entry, {**GARDEN, "position": 1, "touch_url": f" {TOUCH}"})
    assert entry.options[CONF_DASHBOARD_PAGES][0] == {**GARDEN, "order": 1, "touch_url": TOUCH}
    flow = _options_flow(entry)
    _step(flow, "dashboard_page_list")
    form = _step(flow, "page_2")
    shown = {str(field): (field.description or {}).get("suggested_value")
             for field in form["data_schema"].schema["page_2"].schema.schema}
    assert shown["touch_url"] == TOUCH
    shown.pop("touch_url")
    _step(flow, "dashboard_pages", {"page_2": shown})
    assert entry.options[CONF_DASHBOARD_PAGES][0] == {**GARDEN, "order": 1}
    # The forms without the fields keep it.
    saved = {CONF_DASHBOARD_PAGES: [{"name": DASHBOARD_STATUS_PAGE, "order": 1}, {**GARDEN, "order": 2, "touch_url": TOUCH}]}
    result, errors = dashboard_pages_input(saved, {"page_1": {}, "page_2": {"name": "Garden", "position": 2}})
    assert errors == {}
    assert result[CONF_DASHBOARD_PAGES][1] == {**GARDEN, "order": 2, "touch_url": TOUCH}
