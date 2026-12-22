"""Outdoor unit devices and entities, the station ring, and the 2.x migration."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo

from custom_components.bticino_c300x import (
    call_sync,
    identity_migration,
    unit_entity,
)
from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x._api_normalize import normalize_activations
from custom_components.bticino_c300x.button import C300XDeviceActivationButton
from custom_components.bticino_c300x.button import async_setup_entry as button_setup
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media.ha_compat import CameraEntityFeature
from custom_components.bticino_c300x.const import (
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_OUTDOOR_UNITS,
    CONF_STATION_ID,
    DOMAIN,
    EVENT_AGENT_EVENT_RECEIVED,
)
from custom_components.bticino_c300x.event import (
    C300XStairLightEventEntity,
    C300XStationRingEventEntity,
    C300XUnitDoorbellEventEntity,
    C300XUnitDoorEventEntity,
)
from custom_components.bticino_c300x.event import async_setup_entry as event_setup
from custom_components.bticino_c300x.identity import (
    StationIdUnknown,
    media_camera_unique_id,
    station_id_known,
    station_mac,
    station_unique_id,
    unit_unique_id,
)
from custom_components.bticino_c300x.unit_platforms import (
    C300XUnitCallSensor,
    C300XUnitCamera,
    C300XUnitDoorButton,
)

ONE = {"default_unit": "20", "units": [{"id": "20", "where": "20", "name": "Gate", "default": True}]}
THREE = {"default_unit": "20", "units": [
    {"id": "20", "where": "20", "name": "Gate", "default": True},
    {"id": "21", "where": "21", "name": ""},
    {"id": "22_1", "where": "22#1", "name": "Garage"},
]}


@pytest.fixture(autouse=True)
def quiet_entities(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(EventEntity, "_trigger_event", lambda self, kind, attrs: self.fired.append((kind, attrs)), raising=False)
    monkeypatch.setattr(unit_entity, "async_dispatcher_connect", lambda *_: lambda: None)
    monkeypatch.setattr(unit_entity, "async_register_unit_device", lambda *_: None)
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *_: None)


@dataclass
class _Runtime:
    calls: C300XCallRegistry = field(default_factory=C300XCallRegistry)
    capabilities: dict[str, Any] = field(default_factory=lambda: {"doorbell_events": True, "locks": True})
    connection_state: Any = field(default_factory=lambda: SimpleNamespace(available=True))
    agent_info: dict[str, Any] = field(default_factory=dict)
    api: Any = None


@dataclass
class _Entry:
    entry_id: str = "entry-1"
    title: str = "Door"
    data: dict[str, Any] = field(default_factory=lambda: {CONF_STATION_ID: "c300x-0123456789ab"})
    options: dict[str, Any] = field(default_factory=dict)
    version: int = 2
    runtime_data: _Runtime = field(default_factory=_Runtime)
    unloads: list[Any] = field(default_factory=list)

    def async_on_unload(self, cancel: Any) -> None:
        self.unloads.append(cancel)


def _entry(units: dict[str, Any]) -> _Entry:
    entry = _Entry()
    entry.runtime_data.calls.set_units(normalize_outdoor_units(units))
    return entry


def _added(entity: Any) -> Any:
    """The entity as Home Assistant adds it, listening on a stand-in bus."""

    entity.fired = []
    entity.hass = SimpleNamespace(bus=SimpleNamespace(async_listen=lambda *_: lambda: None))
    asyncio.run(entity.async_added_to_hass())
    entity.hass = None
    return entity


def _setup(entry: _Entry, *, rings_only: bool = True) -> list[Any]:
    added: list[Any] = []
    asyncio.run(event_setup(SimpleNamespace(), entry, added.extend))  # type: ignore[arg-type]
    if rings_only:
        added = [entity for entity in added if isinstance(entity, (C300XStationRingEventEntity, C300XUnitDoorbellEventEntity))]
    return [_added(entity) for entity in added]


def _send(entities: list[Any], entry: _Entry, key: str, scheduled: list[str] | None = None, **data: Any) -> None:
    """The agent event as the webhook puts it on the bus, with the call fields of call_sync."""

    def schedule(work: Any, name: str) -> None:
        work.close()
        if scheduled is not None:
            scheduled.append(name)

    entry.async_create_background_task = lambda _hass, work, name, **kw: schedule(work, name)
    hass = SimpleNamespace()
    fields = call_sync.async_apply_call_event(hass, entry, key, {  # type: ignore[arg-type]
        "call_id": data.get("call_id"), "unit": data.get("unit_id"), "attribution": data.get("attribution"),
        "press_seq": data.get("press_seq"),
    })
    event = SimpleNamespace(data={"entry_id": entry.entry_id, "event_type": key, "event_at": "now",
                                  "call_id": data.get("call_id"), **fields})
    for entity in entities:
        entity._agent_event(event)


def _fired(entities: list[Any]) -> dict[str, list[Any]]:
    return {
        entity.unique_id: [attrs["call_id"] for _kind, attrs in entity.fired]
        for entity in entities
    }


@pytest.mark.parametrize("flag", [True, False, None, 1, "true", {"supported": True}])
def test_floor_bell_is_a_separate_station_event(flag: Any) -> None:
    from custom_components.bticino_c300x.capabilities import events_for_capabilities

    entry = _entry(THREE)
    caps = entry.runtime_data.capabilities
    if flag is not None:
        caps["floor_bell"] = flag
    entities = _setup(entry, rings_only=False)
    bells = [e for e in entities if e.translation_key == "floor_bell"]
    assert len(bells) == int(flag is True)
    assert ("floor_bell.pressed" in events_for_capabilities(caps)) is (flag is True)
    if not bells:
        return
    bell, = bells
    assert bell.unique_id == station_unique_id(entry, "floor_bell")
    assert bell.entity_registry_enabled_default is False
    assert bell.device_info == next(e.device_info for e in entities if isinstance(e, C300XStationRingEventEntity))
    _send(entities, entry, "floor_bell_pressed")
    assert bell.fired == [("ring", {})]
    assert not any(e.fired for e in entities if e is not bell)
    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", unit_id="20", attribution="caller_frame")
    bell._agent_event(SimpleNamespace(data={"entry_id": "other", "event_type": "floor_bell_pressed"}))
    assert bell.fired == [("ring", {})]


def test_identity_is_the_station_not_the_entry() -> None:
    entry = _Entry()
    assert station_unique_id(entry, "ringer_mute") == "c300x-0123456789ab_ringer_mute"
    assert unit_unique_id(entry, "22_1", "door") == "c300x-0123456789ab_unit_22_1_door"
    assert station_mac(entry) == "01:23:45:67:89:ab"
    # An entry from before 3.1.0 has no id until its migration: the entry id
    # never stands in.
    legacy = _Entry(data={}, version=1)
    assert not station_id_known(legacy)
    with pytest.raises(StationIdUnknown):
        station_unique_id(legacy, "doorbell_camera")
    with pytest.raises(StationIdUnknown):
        station_mac(legacy)
    assert media_camera_unique_id(legacy) is None
    legacy.data = {CONF_STATION_ID: "c300x-0123456789ab", CONF_OUTDOOR_UNITS: ONE}
    assert station_id_known(legacy)
    # The station's camera, whichever unit is the default.
    assert media_camera_unique_id(legacy) == "c300x-0123456789ab_doorbell_camera"
    legacy.data = {CONF_STATION_ID: "c300x-0123456789ab", CONF_OUTDOOR_UNITS: {**THREE, "default_unit": "21"}}
    assert media_camera_unique_id(legacy) == "c300x-0123456789ab_doorbell_camera"


def test_one_unit_rings_on_the_station_at_once_and_on_the_unit_when_it_is_named() -> None:
    entry = _entry(ONE)
    entities = _setup(entry)
    assert [type(entity) for entity in entities] == [C300XStationRingEventEntity, C300XUnitDoorbellEventEntity]

    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", attribution="pending")
    assert _fired(entities) == {
        "c300x-0123456789ab_ring": ["0badc0de-1"],
        "c300x-0123456789ab_unit_20_doorbell": [],
    }
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="20",
          attribution="caller_frame")
    assert _fired(entities)["c300x-0123456789ab_unit_20_doorbell"] == ["0badc0de-1"]
    # The same identification again does not ring the unit a second time.
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="20",
          attribution="default_fallback")
    assert _fired(entities)["c300x-0123456789ab_unit_20_doorbell"] == ["0badc0de-1"]


def _bus(entities: list[Any], entry: _Entry, key: str, **data: Any) -> None:
    """A station frame as the webhook puts it on the bus."""

    event = SimpleNamespace(data={
        "event_type": key, "entry_id": entry.entry_id, "unit": data.get("unit"),
        "call_id": data.get("call_id"), "event_at": "now", "data": data,
    })
    for entity in entities:
        entity._agent_event(event)


def test_a_door_frame_fires_its_units_door_and_the_stair_light_fires_on_the_station() -> None:
    entry = _entry(THREE)
    entry.runtime_data.capabilities["stair_light"] = True
    entities = _setup(entry, rings_only=False)
    doors = {entity.unit_id: entity for entity in entities if isinstance(entity, C300XUnitDoorEventEntity)}
    (stair,) = [entity for entity in entities if isinstance(entity, C300XStairLightEventEntity)]
    assert set(doors) == {"20", "21", "22_1"}
    assert doors["21"].unique_id == "c300x-0123456789ab_unit_21_door_event"
    assert doors["21"].event_types == ["opened"] and stair.event_types == ["activated"]
    assert stair.unique_id == "c300x-0123456789ab_stair_light_event"

    # Whatever opened it: in a call, and outside one (from the station or the app).
    _bus(entities, entry, "door_unlock_started", unit="21", call_id="0badc0de-1", address="21")
    _bus(entities, entry, "door_unlock_started", unit="20", call_id=None, address="20")
    # The release of the lock, another station, or a lock of no unit fire nothing.
    _bus(entities, entry, "door_unlock_ended", unit="21", call_id=None, address="21")
    _bus(entities, entry, "door_unlock_started", unit=None, call_id=None, address="4")
    _bus(entities, _Entry(entry_id="entry-2"), "door_unlock_started", unit="21", address="21")
    assert {unit: door.fired for unit, door in doors.items()} == {
        "20": [("opened", {"call_id": None})],
        "21": [("opened", {"call_id": "0badc0de-1"})],
        "22_1": [],
    }
    _bus(entities, entry, "stair_light_activated", address="0")
    _bus(entities, entry, "stair_light_released", address="0")
    assert stair.fired == [("activated", {"address": "0"})]


def test_the_door_and_stair_light_events_follow_the_capabilities() -> None:
    entry = _entry(ONE)
    entry.runtime_data.capabilities = {"doorbell_events": True}
    assert [type(entity) for entity in _setup(entry, rings_only=False)] == [
        C300XStationRingEventEntity, C300XUnitDoorbellEventEntity,
    ]
    entry.runtime_data.capabilities = {"locks": True, "stair_light": True}
    assert [type(entity) for entity in _setup(entry, rings_only=False)] == [
        C300XStairLightEventEntity, C300XUnitDoorEventEntity,
    ]


def test_a_ring_at_a_unit_the_station_had_not_listed_rings_that_unit() -> None:
    # The station listed one unit; a visitor rings at another one.
    entry = _entry(ONE)
    entities = _setup(entry)
    station, gate = entities
    registry = entry.runtime_data.calls

    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", attribution="pending")
    scheduled: list[str] = []
    _send(entities, entry, "call_caller_identified", scheduled, call_id="0badc0de-1", unit_id="21",
          attribution="caller_frame")
    # Not the default unit: its visitor is at unit 21.
    assert _fired(entities) == {station.unique_id: ["0badc0de-1"], gate.unique_id: []}
    # The units are read again, also when outdoor_units.changed was lost.
    assert any("units" in name for name in scheduled), scheduled

    # The read adds unit 21; its event fires for the call when its entity is added.
    registry.set_units(normalize_outdoor_units({"default_unit": "20", "units": [
        *ONE["units"], {"id": "21", "where": "21", "name": "Garden"}]}))
    garden = _added(C300XUnitDoorbellEventEntity(entry, registry.units["21"]))  # type: ignore[arg-type]
    assert garden.fired == [("ring", {
        "call_id": "0badc0de-1", "unit": "21", "unit_name": "Garden", "attribution": "caller_frame",
    })]
    # Once only, and the next ring of unit 21 fires at once.
    garden._claim_rings()
    assert len(garden.fired) == 1
    _send([station, gate, garden], entry, "doorbell_pressed", call_id="0badc0de-2", unit_id="21",
          attribution="caller_frame")
    assert [attrs["call_id"] for _kind, attrs in garden.fired] == ["0badc0de-1", "0badc0de-2"]
    assert registry.waiting_rings == {}


def test_with_several_units_the_unit_rings_when_the_caller_is_known() -> None:
    entry = _entry(THREE)
    entities = _setup(entry)
    station, gate, garden, garage = entities

    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", attribution="pending")
    assert _fired(entities) == {
        station.unique_id: ["0badc0de-1"], gate.unique_id: [], garden.unique_id: [], garage.unique_id: [],
    }
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="22_1",
          attribution="caller_frame")
    assert garage.fired[0][1] == {
        "call_id": "0badc0de-1", "unit": "22_1", "unit_name": "Garage", "attribution": "caller_frame",
    }
    # A second unit within a second: the agent opens its call with the unit bound.
    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-2", unit_id="21", attribution="caller_frame")
    assert _fired(entities) == {
        station.unique_id: ["0badc0de-1", "0badc0de-2"], gate.unique_id: [],
        garden.unique_id: ["0badc0de-2"], garage.unique_id: ["0badc0de-1"],
    }
    # Another entry's events and events without a call change nothing.
    for entity in entities:
        entity._agent_event(SimpleNamespace(data={"entry_id": "other", "event_type": "doorbell_pressed",
                                                  "call_id": "0badc0de-3"}))
        entity._agent_event(SimpleNamespace(data={"entry_id": "entry-1", "event_type": "doorbell_pressed"}))
    assert len(station.fired) == 2


def test_station_reports_only_the_confirmed_name_of_this_press() -> None:
    entry = _entry(THREE)
    station = _setup(entry)[0]
    call_id = "0badc0de-1"
    for press, unit, attribution, expected in (
        (1, "22_1", "caller_frame", "Garage"),
        (2, "20", "default_fallback", None),
        (3, "21", "caller_frame", None),
    ):
        _send([], entry, "doorbell_pressed", call_id=call_id, press_seq=press, unit_id=unit, attribution=attribution)
        _bus([station], entry, "doorbell_pressed", call_id=call_id, press_seq=press, unit=unit)
        assert station.fired[-1][1].get("unit_name") == expected


def test_a_later_press_of_the_same_ring_rings_again() -> None:
    entry = _entry(THREE)
    entities = _setup(entry)
    station, gate, garden, garage = entities
    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", attribution="pending", press_seq=1)
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="21",
          attribution="caller_frame", press_seq=1)
    _send(entities, entry, "call_answered", call_id="0badc0de-1")

    # The visitor presses again during the answered call: the agent keeps the call id.
    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", unit_id="21", attribution="caller_frame",
          press_seq=2)
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="21",
          attribution="caller_frame", press_seq=2)
    assert _fired(entities) == {
        station.unique_id: ["0badc0de-1", "0badc0de-1"], gate.unique_id: [],
        garden.unique_id: ["0badc0de-1", "0badc0de-1"], garage.unique_id: [],
    }
    assert entry.runtime_data.calls.unit_state("21") == ("answered", "0badc0de-1")


def test_a_late_caller_frame_rings_the_real_unit_after_the_default() -> None:
    entry = _entry(THREE)
    entities = _setup(entry)
    station, gate, garden, garage = entities
    _send(entities, entry, "doorbell_pressed", call_id="0badc0de-1", attribution="pending")
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="20",
          attribution="default_fallback")
    _send(entities, entry, "call_caller_identified", call_id="0badc0de-1", unit_id="22_1",
          attribution="caller_frame")
    assert _fired(entities) == {
        station.unique_id: ["0badc0de-1"], gate.unique_id: ["0badc0de-1"],
        garden.unique_id: [], garage.unique_id: ["0badc0de-1"],
    }
    assert garage.fired[0][1]["attribution"] == "caller_frame"
    assert entry.runtime_data.calls.unit_state("20") == ("idle", None)
    assert entry.runtime_data.calls.unit_state("22_1") == ("ringing", "0badc0de-1")


def test_call_sensor_follows_the_units_call() -> None:
    entry = _entry(THREE)
    sensor = C300XUnitCallSensor(entry, entry.runtime_data.calls.units["21"])  # type: ignore[arg-type]
    assert (sensor.native_value, sensor.extra_state_attributes["call_id"]) == ("idle", None)
    registry = entry.runtime_data.calls
    registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-1", "unit": "21"})
    assert (sensor.native_value, sensor.extra_state_attributes["call_id"]) == ("ringing", "0badc0de-1")
    registry.apply_event("call_answered", {"call_id": "0badc0de-1", "answered_by": "station"})
    assert sensor.native_value == "answered"
    assert sensor.extra_state_attributes["answered_by"] == "station"
    registry.apply_event("call_ended", {"call_id": "0badc0de-1", "reason": "hangup"})
    assert sensor.native_value == "idle"
    assert sensor.options == ["idle", "ringing", "answered", "viewing"]


def test_door_button_opens_its_own_unit() -> None:
    calls: list[tuple[str, str | None]] = []

    class Api:
        async def async_unlock_outdoor_unit(self, unit_id: str, call_id: str | None = None) -> dict[str, Any]:
            calls.append((unit_id, call_id))
            return {"ok": True}

    entry = _entry(THREE)
    entry.runtime_data.api = Api()
    fired: list[Any] = []
    button = C300XUnitDoorButton(entry, entry.runtime_data.calls.units["22_1"])  # type: ignore[arg-type]
    button.hass = SimpleNamespace(bus=SimpleNamespace(async_fire=lambda *args: fired.append(args)))
    asyncio.run(button.async_press())
    assert calls == [("22_1", None)]
    # The station's frame fires the Door event; the button fires nothing itself.
    assert fired == []
    assert button.unique_id == "c300x-0123456789ab_unit_22_1_door"
    assert button.device_info == DeviceInfo(identifiers={("bticino_c300x", "c300x-0123456789ab:unit:22_1")})


def test_a_unit_camera_shows_and_announces_its_own_retained_still(tmp_path, monkeypatch) -> None:
    from homeassistant.components.camera import Camera, CameraImageView
    from homeassistant.components.http import KEY_AUTHENTICATED
    from test_stream_snapshot_store import jpeg

    from custom_components.bticino_c300x.camera_media import scoped_source
    from custom_components.bticino_c300x.scoped_media_index import MediaOrigin
    from custom_components.bticino_c300x.snapshots import (
        SIGNAL_SNAPSHOT_CHANGED,
        StreamSnapshots,
    )

    async def run():
        entry = _entry(THREE)
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        manager = StreamSnapshots(hass, entry)
        manager.notify = lambda: None
        hass.data[DOMAIN] = {"stream_snapshots": {entry.entry_id: manager}}
        unit = entry.runtime_data.calls.units["21"]
        camera = C300XUnitCamera(entry, unit)
        camera.entity_id = "camera.gate"
        camera.hass = hass
        write = Mock()
        connect = Mock(return_value=lambda: None)
        monkeypatch.setattr(scoped_source, "async_dispatcher_connect", connect)
        monkeypatch.setattr(camera, "async_write_ha_state", write)
        wanted = jpeg((32, 24))
        try:
            saved = await manager.save(wanted, "own-camera", origin=MediaOrigin(unit_id="21"))
            await manager.save(jpeg((48, 32)), "other-camera", origin=MediaOrigin(unit_id="22_1"))
            await manager.save(jpeg((64, 48)), "station")
            # HA's own camera image path (room tiles, picture cards) serves this unit's still.
            request = type("Request", (dict,), {"query": {}})({KEY_AUTHENTICATED: True})
            proxy = CameraImageView(SimpleNamespace(get_entity=lambda _: camera))
            assert (await proxy.get(request, camera.entity_id)).body == wanted
            await camera.async_added_to_hass()
            assert camera.extra_state_attributes["snapshot_latest"] == saved.name
            assert camera.entity_picture.startswith(f"/api/camera_proxy/{camera.entity_id}?token=")
            assert f"v={saved.name}" in camera.entity_picture
            connect.assert_called_once()
            assert connect.call_args.args[:2] == (hass, SIGNAL_SNAPSHOT_CHANGED)
            on_snapshot = connect.call_args.args[2]
            write.assert_not_called()
            updated = await manager.save(wanted, "next-camera", origin=MediaOrigin(unit_id="21"))
            assert updated is not None and updated.name != saved.name
            on_snapshot(entry.entry_id)
            assert camera.extra_state_attributes["snapshot_latest"] == updated.name
            assert f"v={updated.name}" in camera.entity_picture
            write.assert_called_once()
            on_snapshot(entry.entry_id)
            write.assert_called_once()
            # The address is HA's own camera picture, whatever format the HA version uses.
            monkeypatch.setattr(Camera, "entity_picture", property(lambda self: "/api/camera_proxy_stream/x?t=1"))
            assert camera.entity_picture == f"/api/camera_proxy_stream/x?t=1&v={updated.name}"
            manager.default_on = False
            assert await camera.async_camera_image() is None
        finally:
            await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("unit_id,where", [("21", "21"), ("22_1", "22#1")])
def test_outdoor_camera_offers_only_its_own_live_source(unit_id: str, where: str) -> None:
    units = {"units": [ONE["units"][0], {"id": unit_id, "where": where, "unit_stream_supported": True}]}
    entry = _entry(units)
    entry.options.update(agent_host="[fe80::1%25eth0]", video_enabled=True)
    entry.runtime_data.capabilities["unit_stream"] = True
    camera = C300XUnitCamera(entry, entry.runtime_data.calls.units[unit_id])  # type: ignore[arg-type]
    expected = f"rtsp://[fe80::1%25eth0]:6554/outdoor-units/{unit_id}/video"
    assert camera.supported_features == CameraEntityFeature.STREAM
    assert asyncio.run(camera.stream_source()) == expected
    # HA probes a stream source while registering providers. No device API calls.
    assert entry.runtime_data.api is None
    # An address stored by an old version is no setting any more.
    entry.options.update(video_stream_path="rtsp://other.invalid:6555/custom", video_port=6555)
    assert asyncio.run(camera.stream_source()) == expected
    for flag in [False, None, 1, "true"]:
        entry.runtime_data.capabilities["unit_stream"] = flag
        assert not camera.supported_features
        assert asyncio.run(camera.stream_source()) is None
    entry.runtime_data.capabilities["unit_stream"] = True
    entry.runtime_data.calls.set_units(normalize_outdoor_units(ONE))
    assert not camera.supported_features
    assert asyncio.run(camera.stream_source()) is None


@pytest.mark.parametrize("flag", [{}, {"unit_stream_supported": False}, {"unit_stream_supported": 1},
                                  {"unit_stream_supported": "true"}, {"unit_stream_supported": {"supported": True}}])
def test_legacy_implicit_default_does_not_grant_an_exact_stream(flag) -> None:
    entry = _entry({"units": [{**ONE["units"][0], "on_demand_supported": True, **flag}]})
    entry.options.update(agent_host="front", video_enabled=True)
    entry.runtime_data.capabilities["unit_stream"] = True
    unit = entry.runtime_data.calls.units["20"]
    camera = C300XUnitCamera(entry, unit)
    assert unit.on_demand_supported
    assert asyncio.run(camera.stream_source()) is None
    assert not camera.supported_features
    assert not unit.unit_stream_supported


@pytest.mark.parametrize("loss", ["unit", "station", "offline", "unloading", "unload", "replacement"])
@pytest.mark.parametrize("opening", [False, True], ids=["active", "in-flight"])
def test_unit_camera_closes_revoked_webrtc_offer(loss, opening) -> None:
    async def run():
        units = {"units": [{**ONE["units"][0], "on_demand_supported": True, "unit_stream_supported": True}]}
        entry = _entry(units)
        entry.runtime_data.capabilities["unit_stream"] = True
        entry.options.update(agent_host="front", video_enabled=True)
        camera = C300XUnitCamera(entry, entry.runtime_data.calls.units["20"])
        camera._last_source = await camera.stream_source()
        assert camera._last_source is not None
        assert camera.camera_capabilities.frontend_stream_types == {"web_rtc"}
        assert await camera.async_create_stream() is None
        entered, resume = asyncio.Event(), asyncio.Event()

        async def pending(entity, _sdp, _id, send):
            assert await entity.stream_source() == camera._last_source
            entered.set()
            await resume.wait()
            send(WebRTCAnswer("answer"))

        provider = SimpleNamespace(async_is_supported=lambda _: True, async_handle_async_webrtc_offer=pending,
                                   async_close_session=Mock())
        camera.hass = SimpleNamespace(data={DATA_WEBRTC_PROVIDERS: [provider]})
        send = Mock()
        request = asyncio.create_task(camera.async_handle_async_webrtc_offer("sdp", "old", send))
        await asyncio.wait_for(entered.wait(), 1)
        if not opening:
            resume.set()
            await request
            send.assert_called_once()
        if loss == "unit":
            entry.runtime_data.calls.set_units(normalize_outdoor_units({"units": [
                {**units["units"][0], "unit_stream_supported": False},
            ]}))
        elif loss == "station":
            entry.runtime_data.capabilities["unit_stream"] = False
        elif loss == "offline":
            entry.runtime_data.connection_state.available = False
        elif loss == "unload":
            await camera.async_will_remove_from_hass()
        elif loss == "unloading":
            entry.state = ConfigEntryState.UNLOAD_IN_PROGRESS
        else:
            entry.runtime_data = _entry(units).runtime_data
            entry.runtime_data.capabilities["unit_stream"] = True
        camera._sync_source(entry.entry_id)
        provider.async_close_session.assert_called_with("old")
        resume.set()
        await request
        assert send.call_count == (0 if opening else 1)
        assert await camera.stream_source() is None
        assert not camera.supported_features
        assert await camera.async_create_stream() is None

    asyncio.run(run())


def test_every_door_button_names_its_lock_the_same_way() -> None:
    entry = _entry({"default_unit": "20", "units": [
        {"id": "20", "where": "20", "name": "Gate", "default": True},
        {"id": "21", "where": "21", "name": ""},
        {"id": "22_1", "where": "22#1", "lock_where": "23", "name": "Garage"},
    ]})
    # The agent's own lock entry: not an address, so it names no unit's lock.
    entry.runtime_data.capabilities["locks"] = {
        "supported": True, "default_id": "default", "locks": [{"id": "default", "name": "Main door"}],
    }
    units = entry.runtime_data.calls.units

    def attributes() -> dict[str, Any]:
        return {
            unit_id: C300XUnitDoorButton(entry, units[unit_id]).extra_state_attributes  # type: ignore[arg-type]
            for unit_id in units
        }

    # The default unit is no special case: the lock's bus address and the unit's name.
    assert attributes() == {
        "20": {"unit_id": "20", "on_demand_supported": False, "lock_address": "20", "lock_name": "Gate"},
        "21": {"unit_id": "21", "on_demand_supported": False, "lock_address": "21", "lock_name": None},
        "22_1": {"unit_id": "22_1", "on_demand_supported": False, "lock_address": "23", "lock_name": "Garage"},
    }
    # A name the agent reports for a lock address is that lock's name.
    entry.runtime_data.capabilities["locks"]["locks"].append({"id": "23", "name": "Garage gate"})
    assert attributes()["22_1"] == {"unit_id": "22_1", "on_demand_supported": False, "lock_address": "23", "lock_name": "Garage gate"}


def test_unit_camera_exposes_its_unit_id() -> None:
    entry = _entry(THREE)
    camera = C300XUnitCamera(entry, entry.runtime_data.calls.units["22_1"])  # type: ignore[arg-type]
    assert camera.extra_state_attributes["unit_id"] == "22_1"


def test_unit_camera_reports_full_current_bus_address_not_default_id() -> None:
    entry = _entry(STATION)
    camera = C300XUnitCamera(entry, entry.runtime_data.calls.units["20"])  # type: ignore[arg-type]
    assert camera.extra_state_attributes["unit_id"] == "20"
    assert camera.extra_state_attributes["bus_address"] == "20#2"
    entry.runtime_data.calls.set_units(normalize_outdoor_units({"units": []}))
    assert "bus_address" not in camera.extra_state_attributes


def test_unit_camera_reports_whether_its_unit_has_a_camera(monkeypatch: pytest.MonkeyPatch) -> None:
    # A tester's C300X 1.7.x: units 20, 21 and "Scala A" at 23 without a camera.
    entry = _entry({"default_unit": "20", "units": [
        {"id": "20", "where": "20", "default": True, "video": True},
        {"id": "21", "where": "21"},
        {"id": "22", "where": "22", "video": "no"},
        {"id": "23", "where": "23", "video": False},
    ]})
    units = entry.runtime_data.calls.units
    assert [units[n].video for n in ("20", "21", "22", "23")] == [True, None, None, False]
    cameras = {n: C300XUnitCamera(entry, units[n]) for n in units}  # type: ignore[arg-type]
    assert {n: c.extra_state_attributes["video"] for n, c in cameras.items()} == {
        "20": True, "21": None, "22": None, "23": False,
    }
    offers: list[tuple[str, bool]] = []

    async def fixed_offer(self: Any, offer: str, session_id: str, send: Any, source: Any, *, save_still: bool) -> None:
        offers.append((self.unit_id, save_still))

    monkeypatch.setattr(C300XUnitCamera, "_async_fixed_offer", fixed_offer)
    for camera in cameras.values():
        asyncio.run(camera.async_handle_async_webrtc_offer("offer", "session", lambda _message: None))
    # A unit without a camera keeps no still; an unknown one may turn out to have one.
    assert offers == [("20", True), ("21", True), ("22", True), ("23", False)]


def test_each_entrance_keeps_one_fixed_camera_on_inventory_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.bticino_c300x.camera_units import async_add_unit_cameras

    entry = _entry(ONE)
    entry.runtime_data.capabilities["unit_stream"] = True
    listeners = []
    monkeypatch.setattr(unit_entity, "async_dispatcher_connect",
                        lambda _hass, _signal, cb: listeners.append(cb) or (lambda: None))
    entities: list[Any] = []
    station = object()
    async_add_unit_cameras(SimpleNamespace(), entry, entities.extend, lambda: station)
    assert entities[0] is station and [e.unit_id for e in entities[1:]] == ["20"]
    entry.runtime_data.calls.set_units(normalize_outdoor_units(THREE))
    for cb in listeners:
        cb(entry.entry_id)
    fixed = [e.unit_id for e in entities if e is not station]
    assert sorted(fixed) == ["20", "21", "22_1"]
    entry.runtime_data.calls.set_units(normalize_outdoor_units({
        "default_unit": "23", "units": [{"id": n, "where": n} for n in ("20", "21", "23")],
    }))
    for cb in listeners:
        cb(entry.entry_id)
    assert entities.count(station) == 1
    fixed = [e.unit_id for e in entities if e is not station]
    assert sorted(fixed) == ["20", "21", "22_1", "23"]


def test_live_inventory_controls_on_demand_metadata() -> None:
    entry = _entry(THREE)
    unit = entry.runtime_data.calls.units["22_1"]
    camera = C300XUnitCamera(entry, unit)  # type: ignore[arg-type]
    door = C300XUnitDoorButton(entry, unit)  # type: ignore[arg-type]
    for fields, expected in [
        ({}, False), ({"on_demand_supported": True}, True), ({"on_demand_supported": 1}, False),
        ({"on_demand_supported": "true"}, False), ({"on_demand_supported": False}, False),
        ({"on_demand_supported": True}, True), ({}, False),
    ]:
        entry.runtime_data.calls.set_units(normalize_outdoor_units({
            "units": [{"id": unit.id, "where": unit.where, **fields}],
        }))
        for entity in (camera, door):
            assert entity.extra_state_attributes["on_demand_supported"] is expected


# An example archive.xml: the units Eingangstür (0#2), Hof (1) and
# Werkstatt (2), and in <obj cid="10050"> their locks Eingangstür, Hoftor and Werkstatttor.
STATION = {"default_unit": "20", "units": [
    {"id": "20", "where": "20#2", "name": "Eingangstür", "default": True},
    {"id": "21", "where": "21", "name": "Hof"},
    {"id": "22", "where": "22", "name": "Werkstatt"},
]}


def _activation(item_id: str, name: str, kind: str, address: str | None, source: str = "station",
                unit: str | None = None) -> dict[str, Any]:
    return {"id": item_id, "name": name, "type": kind, "addressMode": "manual", "address": address,
            "source": source, "executable": True, "unit": unit}


def _buttons(entry: _Entry, *items: dict[str, Any]) -> list[Any]:
    """The buttons of an entry whose agent lists these activations."""

    payload = normalize_activations({"enabled": True, "items": list(items)})

    async def activations() -> dict[str, Any]:
        return payload

    entry.runtime_data.api = SimpleNamespace(async_activations=activations)
    added: list[Any] = []
    asyncio.run(button_setup(SimpleNamespace(), entry, added.extend))  # type: ignore[arg-type]
    return added


def test_the_lock_of_an_outdoor_unit_is_only_that_units_door_button() -> None:
    import json
    from pathlib import Path

    locks = [
        _activation("station_lock_20", "Eingangstür", "lock", "20", unit="20"),
        _activation("station_lock_21", "Hoftor", "lock", "21", unit="21"),
        _activation("station_lock_22", "Werkstatttor", "lock", "22", unit="22"),
    ]
    others = [
        _activation("front_lock", "Front lock", "lock", "26", source="config"),
        _activation("station_lock_27", "Panel lock", "lock", "27"),
        # The agent named a unit Home Assistant does not know (yet).
        _activation("station_lock_23", "Side gate", "lock", "23", unit="23"),
        _activation("station_actuator_25", "Generic", "actuator", "25"),
        _activation("chime", "Chime", "generic", None, source="config"),
        _activation("evening", "Evening", "scenario", None, source="config"),
    ]
    entry = _entry(STATION)
    entry.runtime_data.capabilities = {"locks": True, "activations": {"supported": True}}
    added = _buttons(entry, *locks, *others)

    station = {button._activation_id: button for button in added if isinstance(button, C300XDeviceActivationButton)}
    assert set(station) == {item["id"] for item in others}
    assert station["station_actuator_25"].icon == "mdi:electric-switch"
    doors = {button.unit_id: button for button in added if isinstance(button, C300XUnitDoorButton)}
    assert set(doors) == {"20", "21", "22"}
    # The lock's name as on the station's display; a lock named like its unit
    # keeps Door unlock, since the displayed name starts with the unit's.
    assert {unit: getattr(door, "_attr_name", None) for unit, door in doors.items()} == {
        "20": None, "21": "Hoftor", "22": "Werkstatttor",
    }
    assert {door.translation_key for door in doors.values()} == {"door"}
    assert doors["21"].unique_id == "c300x-0123456789ab_unit_21_door"
    assert {unit: door.extra_state_attributes for unit, door in doors.items()} == {
        "20": {"unit_id": "20", "on_demand_supported": False, "lock_address": "20", "lock_name": "Eingangstür"},
        "21": {"unit_id": "21", "on_demand_supported": False, "lock_address": "21", "lock_name": "Hoftor"},
        "22": {"unit_id": "22", "on_demand_supported": False, "lock_address": "22", "lock_name": "Werkstatttor"},
    }
    icons_file = Path(__file__).parents[1] / "custom_components" / "bticino_c300x" / "icons.json"
    icons = json.loads(icons_file.read_text(encoding="utf-8"))
    assert icons["entity"]["button"]["door"] == {"default": "mdi:lock-open-variant"}

    # Without door buttons the locks stay on the station.
    entry = _entry(STATION)
    entry.runtime_data.capabilities = {"activations": {"supported": True}}
    added = _buttons(entry, *locks)
    assert {button._activation_id for button in added if isinstance(button, C300XDeviceActivationButton)} == {
        item["id"] for item in locks
    }


def test_only_addressed_station_activations_move_to_matching_accessories() -> None:
    entry = _entry(STATION)
    entry.runtime_data.capabilities = {"locks": True, "activations": {"supported": True}}
    entry.runtime_data.inventory_devices = {
        ("actuator", "27"), ("lock", "27"), ("lock", "21"), ("lock", "23"),
        ("stair_light", "16"), ("stair_light", "13"), ("actuator", "29#2"), ("light", "31"),
    }
    entry.options = {CONF_DEVICE_ACTIVATION_MODE: "manual", CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: 1,
                     CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: 3}
    added = _buttons(entry,
        _activation("generic_27", "", "actuator", "27"),
        _activation("lock_27", "", "lock", "27"),
        _activation("stair_16", "", "stair_light", "16"),
        _activation("station_lock_21", "", "lock", "21", unit="21"),
        _activation("unit_missing", "", "lock", "23", unit="23"),
        _activation("manual_lock", "", "lock", "27", source="config"),
        _activation("manual_stair", "", "stair_light", "13"),
        _activation("qualifier_missing", "", "actuator", "29"),
        _activation("wrong_kind", "", "stair_light", "31"),
        {**_activation("not_executable", "", "lock", "27"), "executable": False},
    )
    station = next(b.device_info for b in added if b.translation_key == "reboot")
    buttons = {b._activation_id: b for b in added if isinstance(b, C300XDeviceActivationButton)}
    targets = {"generic_27": ("actuator", "27"), "lock_27": ("lock", "27"), "stair_16": ("stair_light", "16")}
    other = {"unit_missing", "manual_lock", "manual_stair", "qualifier_missing", "wrong_kind"}
    assert set(buttons) == targets.keys() | other
    for key, (kind, address) in targets.items():
        assert buttons[key].device_info == DeviceInfo(identifiers={
            (DOMAIN, f"c300x-0123456789ab:accessory:{kind}:{address}"),
        })
    assert all(buttons[key].device_info == station for key in other)
    assert [b.unit_id for b in added if isinstance(b, C300XUnitDoorButton)] == ["20", "21", "22"]
    prior = buttons["lock_27"].device_info
    entry.runtime_data.inventory_devices.clear()
    assert buttons["lock_27"].device_info == prior


def test_a_station_item_without_a_name_is_named_by_home_assistant() -> None:
    # The agent reports only the station's own name, empty when its archive
    # has none. The unit's door button is then Door unlock; another item's
    # button is named by its type and address in Home Assistant's language.
    entry = _entry(STATION)
    entry.runtime_data.capabilities = {"locks": True, "activations": {"supported": True}}
    added = _buttons(
        entry,
        _activation("station_lock_21", "", "lock", "21", unit="21"),
        _activation("station_lock_27", "", "lock", "27"),
        _activation("station_actuator_25", "", "actuator", "25"),
        _activation("station_stair_light", "", "stair_light", "16"),
    )

    door = next(button for button in added if isinstance(button, C300XUnitDoorButton) and button.unit_id == "21")
    assert getattr(door, "_attr_name", None) is None and door.translation_key == "door"
    assert door.extra_state_attributes == {"unit_id": "21", "on_demand_supported": False, "lock_address": "21", "lock_name": "Hof"}
    station = {button._activation_id: button for button in added if isinstance(button, C300XDeviceActivationButton)}
    assert {
        item_id: (getattr(button, "_attr_name", None), button.translation_key, button.translation_placeholders)
        for item_id, button in station.items()
    } == {
        "station_lock_27": (None, "activation_lock", {"address": "27"}),
        "station_actuator_25": (None, "activation_actuator", {"address": "25"}),
        "station_stair_light": (None, "activation_stair_light", {"address": "16"}),
    }
    assert station["station_lock_27"].unique_id == "c300x-0123456789ab_device_activation_station_lock_27"


def test_units_learned_later_get_their_entities(monkeypatch: pytest.MonkeyPatch) -> None:
    signals: list[Any] = []
    monkeypatch.setattr(unit_entity, "async_dispatcher_connect", lambda _hass, _signal, handler: signals.append(handler) or (lambda: None))
    entry = _entry(ONE)
    added: list[Any] = []
    unit_entity.async_track_outdoor_units(
        SimpleNamespace(), entry, added.extend, lambda unit: [unit.id],  # type: ignore[arg-type]
    )
    assert added == ["20"]
    entry.runtime_data.calls.set_units(normalize_outdoor_units(THREE))
    signals[0]("other-entry")
    assert added == ["20"]
    signals[0]("entry-1")
    signals[0]("entry-1")
    assert added == ["20", "21", "22_1"]


# --- Migration -----------------------------------------------------------------


def test_a_fresh_entry_takes_the_station_id_without_moving_anything() -> None:
    entry = _Entry(data={}, version=2)
    assert identity_migration.identity_migration_needed(entry, "c300x-0123456789ab")  # type: ignore[arg-type]
    assert not identity_migration.identity_migration_needed(entry, None)  # type: ignore[arg-type]
    assert not identity_migration.identity_migration_needed(entry, "../bad")  # type: ignore[arg-type]


def test_a_station_event_belongs_to_its_unit_device_else_to_the_station(monkeypatch: pytest.MonkeyPatch) -> None:
    devices = {
        ("bticino_c300x", "c300x-0123456789ab:unit:21"): "device-21",
        ("bticino_c300x", "c300x-0123456789ab"): "device-station",
    }

    def get_device(identifier: tuple[str, str], config_entry_id: str) -> Any:
        assert config_entry_id == "entry-1"
        return SimpleNamespace(id=devices[identifier]) if identifier in devices else None

    monkeypatch.setattr(unit_entity.dr, "async_get", lambda _hass: SimpleNamespace(async_get_device_by_identifier=get_device))
    entry = _entry(THREE)
    assert unit_entity.event_device_id(None, entry, "21") == "device-21"  # type: ignore[arg-type]
    # A unit that rang for the first time has no device yet.
    assert unit_entity.event_device_id(None, entry, "22_1") == "device-station"  # type: ignore[arg-type]
    assert unit_entity.event_device_id(None, entry, None) == "device-station"  # type: ignore[arg-type]


def test_the_last_ring_survives_a_restart() -> None:
    from homeassistant.core import State

    entry = _entry(ONE)
    unit = entry.runtime_data.calls.units["20"]

    def restored(entity: Any, state: State | None) -> Any:
        async def last_state() -> State | None:
            return state

        entity.async_get_last_state = last_state
        return _added(entity)

    ring = State("event.gate_doorbell_ring_event", "2026-11-26T10:00:00.000+00:00", {
        "event_type": "ring", "call_id": "0badc0de-7", "last_ring_at": "2026-11-26T10:00:00+00:00",
    })
    for entity in (C300XUnitDoorbellEventEntity(entry, unit), C300XStationRingEventEntity(entry)):  # type: ignore[arg-type]
        attributes = restored(entity, ring).extra_state_attributes
        assert (attributes["call_id"], attributes["last_ring_at"]) == ("0badc0de-7", "2026-11-26T10:00:00+00:00")
    # Only its own attribute: the event's time is not taken for a ring time.
    without = State(ring.entity_id, ring.state, {"event_type": "ring"})
    assert restored(C300XStationRingEventEntity(entry), without).extra_state_attributes["last_ring_at"] is None  # type: ignore[arg-type]
    never = restored(C300XStationRingEventEntity(entry), State("event.door_station_ring", "unknown", {}))  # type: ignore[arg-type]
    assert never.extra_state_attributes["last_ring_at"] is None
    assert restored(C300XStationRingEventEntity(entry), None).extra_state_attributes["last_ring_at"] is None  # type: ignore[arg-type]


def test_ring_entities_listen_to_the_agent_event_bus() -> None:
    entry = _entry(ONE)
    station = C300XStationRingEventEntity(entry)  # type: ignore[arg-type]
    listened: list[str] = []
    station.hass = SimpleNamespace(bus=SimpleNamespace(async_listen=lambda kind, _cb: listened.append(kind) or (lambda: None)))
    asyncio.run(station.async_added_to_hass())
    assert EVENT_AGENT_EVENT_RECEIVED in listened


def test_only_a_unit_the_station_no_longer_reports_can_be_deleted() -> None:
    import custom_components.bticino_c300x as integration

    entry = _entry(THREE)

    def device(*identifiers: str) -> Any:
        return SimpleNamespace(identifiers={("bticino_c300x", value) for value in identifiers})

    def removable(item: Any) -> bool:
        return asyncio.run(integration.async_remove_config_entry_device(SimpleNamespace(), entry, item))  # type: ignore[arg-type]

    gone = device("c300x-0123456789ab:unit:23")
    assert removable(gone)
    # The station, a unit it still reports, a unit of another station: they stay.
    assert not removable(device("c300x-0123456789ab"))
    assert not removable(device("c300x-0123456789ab:unit:21"))
    assert not removable(device("c300x-0000000000aa:unit:23"))
    # Not loaded: the units the entry kept decide; none kept, nothing goes.
    entry.runtime_data = None  # type: ignore[assignment]
    entry.data = {**entry.data, CONF_OUTDOOR_UNITS: THREE}
    assert removable(gone) and not removable(device("c300x-0123456789ab:unit:22_1"))
    entry.data = {CONF_STATION_ID: "c300x-0123456789ab"}
    assert not removable(gone)
    # Before identity migration, even a saved inventory cannot authorize removal.
    entry.data = {CONF_OUTDOOR_UNITS: THREE}
    assert not removable(gone)


@pytest.mark.parametrize("flag", [True, False, None, 1, "true"])
def test_star_key_is_station_scoped(flag: Any) -> None:
    from custom_components.bticino_c300x.capabilities import events_for_capabilities

    entry = _entry(THREE)
    caps = entry.runtime_data.capabilities
    caps["star_key"] = flag
    entities = _setup(entry, rings_only=False)
    keys = [e for e in entities if e.translation_key == "star_key"]
    assert len(keys) == int(flag is True)
    for edge in ("pressed", "released"):
        assert ("star_key." + edge in events_for_capabilities(caps)) is (flag is True)
    if keys:
        key, = keys
        assert key.unique_id == station_unique_id(entry, "star_key")
        key._agent_event(SimpleNamespace(data={"entry_id": "other", "event_type": "star_key_pressed"}))
        _send(entities, entry, "star_key_pressed")
        _send(entities, entry, "star_key_released")
        assert key.fired == [("pressed", {}), ("released", {})]
        assert not any(e.fired for e in entities if e is not key)


def test_outcome_follows_only_the_confirmed_ring_press() -> None:
    entry = _entry(THREE)
    entry.runtime_data.capabilities["calls"] = True
    outcomes = [entity for entity in _setup(entry, rings_only=False) if entity.translation_key == "call_outcome"]
    assert [entity.unit_id for entity in outcomes] == ["20", "21", "22_1"]
    call = "0badc0de-1"
    data = {"entry_id": entry.entry_id, "unit": "20", "call_id": call, "event_type": "call_answered"}
    raw = {"call_id": call, "unit": "20", "attribution": "caller_frame", "press_seq": 2,
           "answered_by": "display", "duration_ms": 1500}

    def send(payload, **fields):
        for entity in outcomes:
            entity._agent_event(SimpleNamespace(data={**data, **fields, "data": payload}))

    send(raw, entry_id="other")
    send(raw, unit="21")
    for patch in ({"press_seq": True}, {"attribution": "default_fallback"}, {"attribution": "pending"},
                  {"kind": "view"}, {"call_id": "0badc0de-2"}):
        send(raw | patch, event_type="call_ended")
    assert not any(entity.fired for entity in outcomes)
    send(raw)
    send(raw | {"kind": "ring", "reason": "hangup", "duration_ms": 5000}, event_type="call_ended")
    attrs = {"call_id": call, "unit": "20", "unit_name": "Gate", "press_seq": 2, "answered_by": "display"}
    assert outcomes[0].fired == [
        ("answered", attrs | {"duration_ms": 1500}),
        ("ended", attrs | {"duration_ms": 5000, "reason": "hangup"}),
    ]
    send({"press_seq": 1, "duration_ms": 9000}, call_id="0badc0de-2", unit="21", event_type="call_missed")
    assert outcomes[1].fired == [
        ("missed", {"call_id": "0badc0de-2", "unit": "21", "unit_name": None, "press_seq": 1, "duration_ms": 9000}),
    ]
    assert not outcomes[2].fired
