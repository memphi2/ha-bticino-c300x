"""Picture ownership and station-only action targets."""

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.selector import TargetSelector

from custom_components.bticino_c300x import picture_memory, service_target
from tests.test_picture_memory import (
    SAVED,
    _Api,
    _call,
    _service,
    _showing,
    _station,
    _Store,
)


@pytest.fixture(autouse=True)
def _storage(monkeypatch):
    monkeypatch.setattr(picture_memory, "Store", _Store)


@pytest.fixture
def station(monkeypatch):
    domain = service_target.DOMAIN
    entry = SimpleNamespace(domain=domain, state=ConfigEntryState.LOADED)
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: entry))
    devices = {
        key: SimpleNamespace(config_entry_id="one", identifiers={(domain, "c300x-000000000001" + suffix)})
        for key, suffix in (("unit-one-21", ":unit:21"), ("station-one", ""))
    }
    monkeypatch.setattr(service_target.dr, "async_get", lambda _: SimpleNamespace(async_get=devices.get))
    entities = {
        key: SimpleNamespace(platform=domain, device_id=device, translation_key=role, disabled_by=None)
        for key, device, role in (
            ("camera.station", "station-one", "doorbell_camera"),
            ("camera.entrance", "unit-one-21", "unit_camera"),
            ("camera.named", "station-one", None),
            ("button.unlock", "unit-one-21", "door"),
            ("switch.mute", "station-one", "ringer_mute"),
        )
    }
    monkeypatch.setattr(service_target.er, "async_get", lambda _: SimpleNamespace(async_get=entities.get))
    return hass


@pytest.mark.parametrize("name", [
    "show_display_notification", "dismiss_display_notification", "start_home_call",
    "stop_home_call", "stop_doorbell_video", "play_message", "write_text_memo", "send_alert",
])
def test_station_only(name, station):
    call = SimpleNamespace(service=name, data={"device_id": "unit-one-21"})
    with pytest.raises(ServiceValidationError) as err:
        service_target.resolve_service_target(station, call)
    assert err.value.translation_key == "station_target_required"
    call.data = {"entity_id": "camera.entrance"}
    with pytest.raises(ServiceValidationError):
        service_target.resolve_service_target(station, call)
    call.data = {"device_id": "station-one"}
    assert service_target.resolve_service_target(station, call).unit_id is None


@pytest.mark.parametrize("entity", ["switch.mute", "button.unlock", "camera.named"])
def test_picture_rejects_non_live_camera_targets(station, entity):
    call = SimpleNamespace(service="camera_picture", data={"entity_id": entity})
    with pytest.raises(ServiceValidationError) as err:
        service_target.resolve_service_target(station, call)
    assert err.value.translation_key == "picture_target_mismatch"


@pytest.mark.parametrize("entity,unit", [("camera.station", None), ("camera.entrance", "21")])
def test_picture_entity_scope(station, entity, unit):
    call = SimpleNamespace(service="camera_picture", data={"entity_id": entity})
    assert service_target.resolve_service_target(station, call).unit_id == unit


def test_target_selector_filters():
    path = Path(service_target.__file__).with_name("services.yaml")
    actions = yaml.safe_load(path.read_text(encoding="utf-8"))
    for domain, names in (
        ("camera", ("camera_picture", "activate_doorbell_video", "stop_doorbell_video",
                    "answer_call", "hangup_call", "reply_to_call", "start_home_call",
                    "stop_home_call", "capture_doorbell_call", "evaluate_ring_analysis")),
        ("notify", ("send_alert", "show_display_notification", "dismiss_display_notification")),
        ("sensor", ("play_message", "write_text_memo")),
    ):
        for name in names:
            config = TargetSelector(actions[name]["target"]).config
            assert config["entity"] == [{"integration": service_target.DOMAIN, "domain": [domain]}]


@pytest.mark.parametrize("confirmed,unit", [(True, "22"), (False, "21")])
@pytest.mark.parametrize("fields", [{}, {"control": "contrast", "value": 20}])
def test_picture_requires_exact_unit(monkeypatch, confirmed, unit, fields):
    api = _Api()
    entry, memory = _station(api)
    _showing(entry, _call("ring", unit, confirmed=confirmed))
    memory.begin("ring")
    with pytest.raises(ServiceValidationError):
        asyncio.run(_service(entry, monkeypatch, "21")(**fields))
    assert not api.picture and not memory.values


def test_same_unit_new_call_does_not_inherit_pending_write(monkeypatch):
    api = _Api()
    entry, memory = _station(api)
    first = _call("ring", "21")
    _showing(entry, first)
    memory.begin("ring")
    api.on_change = lambda: _showing(entry, replace(first, call_id="0000abcd-5"))
    asyncio.run(_service(entry, monkeypatch, "21")(control="contrast", value=70))
    assert not memory.values and memory.start is None


def test_queued_picture_write_does_not_cross_a_new_press(monkeypatch):
    api = _Api()
    entry, memory = _station(api)
    first = replace(_call("ring", "21"), press_seq=1)
    _showing(entry, first)
    memory.begin("ring")
    picture = _service(entry, monkeypatch, "21")

    async def run():
        async with memory.transaction("21", {}):
            pending = asyncio.create_task(picture(control="contrast", value=70))
            await asyncio.sleep(0)
            assert not pending.done()
            _showing(entry, replace(first, press_seq=2))
        with pytest.raises(ServiceValidationError):
            await pending

    asyncio.run(run())
    assert not api.picture and not memory.values


def test_reset_does_not_replay_another_units_baseline(monkeypatch):
    api = _Api()
    entry, memory = _station(api, SAVED)
    _showing(entry, _call("ring", "21"))
    memory.begin("ring")
    asyncio.run(_service(entry, monkeypatch, "21")())
    _showing(entry, _call("ring", "22"))
    api.picture.clear()
    asyncio.run(_service(entry, monkeypatch, "22")(reset=True))
    assert not api.picture and set(memory.values) == {"21"}


def test_reset_and_write_are_exclusive(monkeypatch):
    api = _Api()
    entry, memory = _station(api, SAVED)
    with pytest.raises(ServiceValidationError):
        asyncio.run(_service(entry, monkeypatch, "21")(reset=True, control="contrast", value=70))
    assert not api.picture and memory.values == SAVED


def test_mismatched_confirmation_is_not_saved(monkeypatch):
    api = _Api()
    entry, memory = _station(api)
    _showing(entry, _call("ring", "21"))
    memory.begin("ring")
    api.on_change = lambda: api.values.update(contrast=40)
    with pytest.raises(HomeAssistantError, match="picture_not_applied"):
        asyncio.run(_service(entry, monkeypatch, "21")(control="contrast", value=70))
    assert not memory.values
