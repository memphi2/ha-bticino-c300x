"""Live camera video on the station display: the Home Assistant side.

A camera tile can carry the address of an H.264 stream. Home Assistant names
the camera to an agent that can show it, puts the name into the tile's data
and keeps the address to itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_event_path import agent_event, connect
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State

from custom_components.bticino_c300x import live_cameras
from custom_components.bticino_c300x._api_display import _ApiDisplayMixin
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
)
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.config_flow_dashboard import (
    dashboard_entity_display_input,
    dashboard_entity_display_overrides,
    dashboard_input_defaults,
)
from custom_components.bticino_c300x.config_flow_tiles import (
    TILE_LABELS,
    async_tile_form,
    tile_field_errors,
    tile_form,
)
from custom_components.bticino_c300x.dashboard import async_dashboard_payload
from custom_components.bticino_c300x.dashboard_entities import (
    normalize_dashboard_entity_display_overrides,
)
from custom_components.bticino_c300x.data import C300XEventState
from custom_components.bticino_c300x.live_camera_address import live_camera_url
from custom_components.bticino_c300x.live_cameras import (
    async_sync_live_cameras,
    async_sync_live_cameras_safely,
    configured_live_cameras,
    live_camera_id,
)

ROOT = Path(__file__).resolve().parents[1]
URL = "rtsp://viewer:s3cr3t-pass@192.0.2.20:554/stream2"
LIVE = {"display": {"live_camera": True}}
LABEL = TILE_LABELS["live"]


@pytest.mark.parametrize("url", [
    "rtsp://192.0.2.20/stream",
    "rtsps://192.0.2.20/stream",
    "rtsp://192.0.2.20:8554/a/b?c=d",
    URL,
    "rtsp://user:p%40ss@192.0.2.20/",
    "rtsp://192.0.2.20/" + "a" * (255 - len("rtsp://192.0.2.20/")),
])
def test_an_address_the_agent_takes_is_kept_as_typed(url):
    assert live_camera_url(f"  {url} ") == url


@pytest.mark.parametrize("url", [
    "",
    "http://192.0.2.20/stream",
    "rtsps://camera.local/stream",
    "rtsp://camera.local/stream",
    "rtsp://[2001:db8::1]/stream",
    "rtsp://192.0.2.20",
    "rtsp:///stream",
    "rtsp://192.0.2.256/stream",
    "rtsp://192.0.2/stream",
    "rtsp://192.0.2.20:0/stream",
    "rtsp://192.0.2.20:65536/stream",
    "rtsp://192.0.2.20:x/stream",
    "rtsp://192.0.2.20:/stream",
    "rtsp://user@192.0.2.20/stream",
    "rtsp://" + "u" * 95 + ":p@192.0.2.20/stream",
    "rtsp://192.0.2.20/with blank",
    'rtsp://192.0.2.20/with"quote',
    "rtsp://192.0.2.20/with\\backslash",
    "rtsp://192.0.2.20/with\ttab",
    "rtsp://192.0.2.20/umlaut-ä",
    "rtsp://192.0.2.20/" + "a" * (256 - len("rtsp://192.0.2.20/")),
])
def test_an_address_the_agent_would_refuse_is_refused(url):
    with pytest.raises(ValueError):
        live_camera_url(url)


def test_the_camera_name_is_the_entity_id_where_the_agent_takes_it():
    assert live_camera_id("camera.front_door") == "camera.front_door"
    long_id = "camera." + "x" * 80
    name = live_camera_id(long_id)
    assert name != long_id and len(name) <= 63 and name == live_camera_id(long_id)
    assert live_cameras._ID_RE.fullmatch(name)


def test_the_stored_address_is_validated_and_belongs_to_camera_tiles_only():
    saved = {"camera.door": {"live_url": URL}}
    assert normalize_dashboard_entity_display_overrides(saved, strict=True) == saved
    assert dashboard_entity_display_overrides(saved) == saved
    bad = {"camera.door": {"width": "half", "live_url": "rtsp://camera.local/stream"}}
    # A stored value that is not valid is never used; a posted one is refused.
    assert normalize_dashboard_entity_display_overrides(bad) == {"camera.door": {"width": "half"}}
    with pytest.raises(ValueError):
        normalize_dashboard_entity_display_overrides(bad, strict=True)
    assert normalize_dashboard_entity_display_overrides({"light.desk": {"live_url": URL}}) == {}
    with pytest.raises(ValueError):
        normalize_dashboard_entity_display_overrides({"light.desk": {"live_url": URL}}, strict=True)


def _settings(overrides=None, entities=("camera.door", "light.desk")):
    return {
        "dashboard_entities": list(entities),
        "dashboard_entity_display_overrides": overrides or {},
    }


def _stored(settings, form, post):
    fields = form.entity_fields(post)
    return fields, dashboard_input_defaults(
        dashboard_entity_display_input(settings, fields)
    )["dashboard_entity_display_overrides"]


def test_the_tiles_form_has_the_address_field_only_for_camera_tiles_of_a_capable_station():
    settings = _settings()
    form = tile_form(settings, live_cameras=True)
    camera, light = form.schema.schema.values()
    assert LABEL in [str(key) for key in camera.schema.schema]
    assert LABEL not in [str(key) for key in light.schema.schema]
    # Elsewhere the form is the one it always was.
    plain = tile_form(settings)
    assert all(LABEL not in [str(key) for key in tile.schema.schema] for tile in plain.schema.schema.values())
    assert all("live" not in shown for shown in plain.shown.values())


def test_the_options_flow_of_a_capable_station_offers_the_field():
    def offered(capabilities):
        flow = SimpleNamespace(
            hass=None, _config_entry=SimpleNamespace(runtime_data=SimpleNamespace(capabilities=capabilities)),
        )
        form = asyncio.run(async_tile_form(flow, _settings(), {}))
        return any("live" in shown for shown in form.shown.values())

    assert offered(LIVE)
    assert not offered({"display": {"live_camera": False}})
    assert not offered({"display": False})
    assert not offered({})
    # The setup and reconfigure flows hold no loaded entry.
    assert not any(
        "live" in shown
        for shown in asyncio.run(async_tile_form(SimpleNamespace(hass=None), _settings(), {})).shown.values()
    )


def test_a_posted_address_is_stored_and_an_emptied_one_removed():
    settings = _settings()
    form = tile_form(settings, live_cameras=True)
    (camera_title, _light_title) = form.sections
    _fields, stored = _stored(settings, form, {camera_title: {LABEL: f" {URL} "}})
    assert stored == {"camera.door": {"live_url": URL}}

    settings = _settings(stored)
    form = tile_form(settings, stored, live_cameras=True)
    assert form.shown[camera_title]["live"] == URL
    # Home Assistant leaves an emptied text field out of the post.
    _fields, emptied = _stored(settings, form, {camera_title: {"Width": "half"}})
    assert emptied == {"camera.door": {"width": "half"}}
    # A section that was not sent keeps its address.
    _fields, kept = _stored(settings, form, {})
    assert kept == stored


def test_a_form_without_the_field_keeps_a_saved_address():
    saved = {"camera.door": {"live_url": URL}}
    settings = _settings(saved)
    form = tile_form(settings, saved)
    (camera_title, _light_title) = form.sections
    _fields, stored = _stored(settings, form, {camera_title: {"Width": "half", "Name": "Door"}})
    assert stored == {"camera.door": {"width": "half", "name": "custom", "custom_name": "Door", "live_url": URL}}


def test_a_camera_taken_off_the_dashboard_loses_its_address():
    saved = {"camera.door": {"live_url": URL}}
    stored = dashboard_input_defaults(_settings(saved, entities=("light.desk",)))
    assert stored["dashboard_entity_display_overrides"] == {}


def test_the_tiles_step_refuses_a_bad_address_and_more_cameras_than_the_agent_keeps():
    cameras = [f"camera.c{index}" for index in range(9)]
    settings = _settings(entities=cameras)
    form = tile_form(settings, live_cameras=True)
    flow = SimpleNamespace(_tile_form=form)
    titles = list(form.sections)

    fields = form.entity_fields({titles[0]: {LABEL: "rtsp://camera.local/stream"}})
    assert tile_field_errors(flow, fields) == {"base": "invalid_live_camera_address"}
    fields = form.entity_fields({title: {LABEL: URL} for title in titles[:8]})
    assert tile_field_errors(flow, fields) == {}
    fields = form.entity_fields({title: {LABEL: URL} for title in titles})
    assert tile_field_errors(flow, fields) == {"base": "too_many_live_cameras"}


def test_the_options_flow_saves_an_address_and_shows_a_bad_one_as_an_error_of_the_tiles_step():
    from test_config_flow_helpers import _options_area, _save_options_area

    entry = SimpleNamespace(
        data={"agent_host": "agent.local", "agent_port": 8092, "agent_token": "token", "device_ui_enabled": True},
        options={"dashboard_entities": ["camera.door"]},
        runtime_data=SimpleNamespace(capabilities=LIVE, agent_info={}),
        entry_id="entry-live",
    )
    flow, form = _options_area(entry, "dashboard_entity_display")
    (title,) = flow._tile_form.sections
    assert LABEL in [str(key) for key in form["data_schema"].schema[title].schema.schema]

    refused = asyncio.run(flow.async_step_dashboard_entity_display(
        form["data_schema"]({title: {LABEL: "rtsp://camera.local/stream", "Name": "Porch", "Width": "half"}})
    ))
    assert (refused["step_id"], refused["errors"]) == (
        "dashboard_entity_display", {"base": "invalid_live_camera_address"},
    )
    assert "dashboard_entity_display_overrides" not in entry.options
    fields = refused["data_schema"].schema[title].schema.schema
    suggested = {str(key): (key.description or {}).get("suggested_value") for key in fields}
    assert suggested["Name"] == "Porch"
    assert suggested[LABEL] == "rtsp://camera.local/stream"
    assert refused["data_schema"]({title: {}})[title]["Width"] == "half"

    result = asyncio.run(flow.async_step_dashboard_entity_display(
        refused["data_schema"]({title: {LABEL: URL, "Width": "auto"}})
    ))
    _save_options_area(entry, result)
    assert entry.options["dashboard_entity_display_overrides"] == {"camera.door": {"live_url": URL}}

    # Emptied again, the tile is the picture tile it was.
    flow, form = _options_area(entry, "dashboard_entity_display")
    result = asyncio.run(flow.async_step_dashboard_entity_display(form["data_schema"]({title: {}})))
    _save_options_area(entry, result)
    assert entry.options["dashboard_entity_display_overrides"] == {}


def test_every_language_has_the_label_the_help_and_both_errors():
    base = ROOT / "custom_components" / "bticino_c300x"
    labels = set()
    for path in (base / "strings.json", *sorted((base / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        label = texts["selector"]["tile_field"]["options"]["live"]
        labels.add(label)
        assert f"**{label}**" in texts["options"]["step"]["dashboard_entity_display"]["description"], path.name
        for flow in ("config", "options"):
            assert "`rtsp:`" in texts[flow]["error"]["invalid_live_camera_address"], path.name
            assert "8" in texts[flow]["error"]["too_many_live_cameras"], path.name
    assert len(labels) == 5
    reference = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert "**Live stream address**" in reference and "H.264" in reference
    assert "the go2rtc add-on" in reference and "serves RTSP to Home Assistant only" in reference


def _entry(capabilities, overrides, *, entities=("camera.door",), api=None):
    return SimpleNamespace(
        entry_id="entry", domain="bticino_c300x", state=ConfigEntryState.LOADED,
        data={"shared_secret": "s3cret"},
        options={
            "device_ui_enabled": True,
            "dashboard_entities": list(entities),
            "dashboard_entity_display_overrides": overrides,
        },
        runtime_data=SimpleNamespace(
            display_image_base_url="http://192.0.2.10:8123", capabilities=capabilities, api=api,
        ),
    )


def _image_item(entry):
    states = {"camera.door": State("camera.door", "idle", {"friendly_name": "Door", "access_token": "tok"})}
    hass = SimpleNamespace(
        data={}, config=SimpleNamespace(language="en", units=SimpleNamespace(temperature_unit="C")),
        states=SimpleNamespace(get=states.get),
    )
    payload = asyncio.run(async_dashboard_payload(hass, entry))
    (item,) = [
        item for page in payload["data"]["pages"] for item in page.get("items", []) if item.get("kind") == "image"
    ]
    return item, json.dumps(payload)


def test_the_tile_names_its_camera_only_with_an_address_on_a_capable_station():
    today, _ = _image_item(_entry({}, {}))
    assert "live_camera" not in today

    item, payload = _image_item(_entry(LIVE, {"camera.door": {"live_url": URL}}))
    assert item == {**today, "live_camera": "camera.door"}
    # The display gets the name; the address stays in Home Assistant.
    assert "192.0.2.20" not in payload and "s3cr3t-pass" not in payload

    for capabilities, overrides in (
        ({}, {"camera.door": {"live_url": URL}}),
        ({"display": {"live_camera": False}}, {"camera.door": {"live_url": URL}}),
        ({"display": False}, {"camera.door": {"live_url": URL}}),
        (LIVE, {}),
        (LIVE, {"camera.door": {"live_url": "rtsp://camera.local/stream"}}),
    ):
        item, _ = _image_item(_entry(capabilities, overrides))
        assert item == today


class _Agent:
    """The agent's camera names as it keeps them, in memory."""

    def __init__(self, known=()):
        self.known = dict.fromkeys(known, "rtsp://192.0.2.99/old")
        self.posts: list[tuple[str, str]] = []
        self.reads = 0
        self.error: Exception | None = None

    async def async_live_cameras(self):
        self.reads += 1
        if self.error is not None:
            raise self.error
        return {"ok": True, "cameras": list(self.known)}

    async def async_set_live_camera(self, camera_id, url):
        self.posts.append((camera_id, url))
        if url:
            self.known[camera_id] = url
        else:
            self.known.pop(camera_id, None)
        return {"ok": True, "cameras": list(self.known)}

    def restart(self):
        self.known.clear()
        self.posts.clear()


def test_the_cameras_are_named_at_setup_and_removed_ones_forgotten():
    agent = _Agent(known=("camera.gone", "camera.door"))
    entry = _entry(LIVE, {"camera.door": {"live_url": URL}, "camera.plain": {"width": "half"}},
                   entities=("camera.door", "camera.plain", "light.desk"), api=agent)
    assert configured_live_cameras(entry) == {"camera.door": URL}

    asyncio.run(async_sync_live_cameras(None, entry))

    # The address may have changed with the options: it is sent although the
    # agent knows the name.
    assert agent.posts == [("camera.gone", ""), ("camera.door", URL)]
    assert agent.known == {"camera.door": URL}


@pytest.mark.parametrize("obsolete", [(), ("camera.old1", "camera.old2")])
def test_reload_during_write_stops_the_old_pass(obsolete):
    class ReloadingAgent(_Agent):
        async def async_set_live_camera(self, camera_id, url):
            await super().async_set_live_camera(camera_id, url)
            entry.runtime_data = None

    agent = ReloadingAgent(known=obsolete)
    names = ("camera.door", "camera.yard")
    entry = _entry(LIVE, {name: {"live_url": URL} for name in names}, entities=names, api=agent)
    asyncio.run(async_sync_live_cameras(None, entry))
    assert agent.posts == ([("camera.old1", "")] if obsolete else [("camera.door", URL)])


def test_a_later_pass_sends_only_what_the_agent_lost():
    agent = _Agent()
    entry = _entry(LIVE, {"camera.door": {"live_url": URL}}, api=agent)
    asyncio.run(async_sync_live_cameras(None, entry))
    agent.posts.clear()

    # A renewal with nothing lost: one read, no write.
    asyncio.run(async_sync_live_cameras(None, entry))
    assert (agent.reads, agent.posts) == (2, [])

    # The agent restarted without Home Assistant hearing of it.
    agent.restart()
    asyncio.run(async_sync_live_cameras(None, entry))
    assert agent.posts == [("camera.door", URL)]


def test_without_cameras_the_agent_is_asked_once_to_forget_what_was_removed():
    agent = _Agent(known=("camera.door",))
    entry = _entry(LIVE, {}, api=agent)
    asyncio.run(async_sync_live_cameras(None, entry))
    assert (agent.reads, agent.posts) == (1, [("camera.door", "")])
    # No renewal wakes the station for nothing.
    asyncio.run(async_sync_live_cameras(None, entry))
    assert (agent.reads, agent.posts) == (1, [("camera.door", "")])


def test_a_station_without_the_capability_is_not_asked():
    for capabilities in ({}, {"display": {"live_camera": False}}, {"display": False}):
        agent = _Agent(known=("camera.other",))
        entry = _entry(capabilities, {"camera.door": {"live_url": URL}}, api=agent)
        asyncio.run(async_sync_live_cameras(None, entry))
        assert (agent.reads, agent.posts) == (0, [])


def test_at_most_eight_cameras_are_named():
    cameras = [f"camera.c{index}" for index in range(10)]
    agent = _Agent()
    entry = _entry(LIVE, {camera: {"live_url": URL} for camera in cameras}, entities=cameras, api=agent)
    asyncio.run(async_sync_live_cameras(None, entry))
    assert [name for name, _ in agent.posts] == cameras[:8]


def test_a_failed_pass_fails_nothing_and_logs_no_address(caplog):
    agent = _Agent()
    agent.error = C300XAgentApiConnectionError("device-agent request timed out")
    entry = _entry(LIVE, {"camera.door": {"live_url": URL}}, api=agent)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(async_sync_live_cameras_safely(None, entry))
        agent.error = None
        asyncio.run(async_sync_live_cameras_safely(None, entry))
    assert agent.posts == [("camera.door", URL)]
    assert "were not named" in caplog.text
    assert "192.0.2.20" not in caplog.text and "s3cr3t-pass" not in caplog.text


def test_an_agent_restart_names_the_cameras_again(tmp_path, monkeypatch):
    async def run(capabilities):
        agent = _Agent()
        entry = _entry(capabilities, {"camera.door": {"live_url": URL}}, api=agent)
        entry.runtime_data.event_state = C300XEventState()
        entry.runtime_data.calls = C300XCallRegistry()
        hass = HomeAssistant(str(tmp_path / "ha"))
        connect(monkeypatch, hass, entry)
        tasks: dict[str, Any] = {}

        def background(_hass, coro, name, *, eager_start=False):
            if "live_cameras" in name:
                tasks[name] = coro
            else:
                coro.close()

        entry.async_create_background_task = background
        await async_sync_live_cameras(hass, entry)
        agent.restart()
        await agent_event(hass, entry, "agent.restarted", {})
        for coro in tasks.values():
            await coro
        return agent.posts

    assert asyncio.run(run(LIVE)) == [("camera.door", URL)]
    assert asyncio.run(run({})) == []


def test_the_agent_calls_follow_the_contract():
    class Api(_ApiDisplayMixin):
        def __init__(self, reply):
            self.reply = reply
            self.requests = []

        async def _request_json(self, method, path, json_data=None, **_kwargs):
            self.requests.append((method, path, json_data))
            return self.reply

    api = Api({"ok": True, "supported": True, "state": "idle", "cameras": ["camera.door"]})
    assert asyncio.run(api.async_live_cameras())["cameras"] == ["camera.door"]
    asyncio.run(api.async_set_live_camera("camera.door", URL))
    asyncio.run(api.async_set_live_camera("camera.door", ""))
    assert api.requests == [
        ("GET", "/api/v1/display/live-cameras", None),
        ("POST", "/api/v1/display/live-cameras", {"id": "camera.door", "url": URL}),
        ("POST", "/api/v1/display/live-cameras", {"id": "camera.door", "url": ""}),
    ]
    for reply in ({"ok": False, "cameras": []}, {"ok": True}, {"ok": True, "cameras": [1]}, []):
        with pytest.raises(C300XAgentApiResponseError):
            asyncio.run(Api(reply).async_live_cameras())


@pytest.mark.usefixtures("entity_ha_boundary")
def test_diagnostics_never_hold_an_address():
    from test_diagnostics import _FakeEntry, _FakeHass

    from custom_components.bticino_c300x.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = _FakeEntry(options={
        "dashboard_entities": ["camera.door"],
        "dashboard_entity_display_overrides": {"camera.door": {"live_url": URL}},
    })
    diagnostics = asyncio.run(async_get_config_entry_diagnostics(_FakeHass(), entry))
    text = json.dumps(diagnostics, default=str)
    assert diagnostics["configuration"]["dashboard_entity_display_override_count"] == 1
    assert "192.0.2.20" not in text and "s3cr3t-pass" not in text and "viewer" not in text
