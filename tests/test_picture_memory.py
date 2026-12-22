"""Picture values the user set are kept per outdoor unit and set again in its next video."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import camera_picture_scope, picture_memory
from custom_components.bticino_c300x import services as service_module
from custom_components.bticino_c300x.agent_contracts import Call
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera import C300XDoorbellCamera
from custom_components.bticino_c300x.camera_media.state_machine import MediaState
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.picture_memory import (
    DATA_PICTURE_MEMORY,
    PictureMemory,
    async_remove_picture_memory,
    async_setup_picture_memory,
)
from custom_components.bticino_c300x.service_target import ServiceTarget
from tests.test_camera import _FakeEntry, _FakeRuntimeData
from tests.test_camera_picture_scope import _OwnedMediaApi

STATION = {"brightness": 50, "contrast": 50, "saturation": 50}


class _Store:
    """The entry's picture store; one per test."""

    saved: Any = None
    removed = False

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    async def async_load(self) -> Any:
        return _Store.saved

    def async_delay_save(self, payload: Any, _delay: float) -> None:
        _Store.saved = payload()

    async def async_remove(self) -> None:
        _Store.removed = True


@pytest.fixture(autouse=True)
def _store(monkeypatch: pytest.MonkeyPatch) -> None:
    _Store.saved, _Store.removed = None, False
    monkeypatch.setattr(picture_memory, "Store", _Store)
    monkeypatch.setattr(camera_picture_scope, "PICTURE_SCOPE_REFRESH_DELAY_SECONDS", 0)


class _Api(_OwnedMediaApi):
    """An agent with a running video whose picture it reads and sets."""

    def __init__(self) -> None:
        super().__init__()
        self.values = dict(STATION)
        self.picture: list[tuple[str | None, int | None]] = []
        self.refuse: set[str] = set()
        self.on_change: Any = None

    async def async_camera_picture(self, control: str | None, value: int | None) -> dict[str, Any]:
        self.picture.append((control, value))
        if control in self.refuse:
            raise C300XAgentApiConnectionError('HTTP 409: {"error":"picture_not_applied"}')
        if control is not None:
            self.values[control] = value  # type: ignore[assignment]
            if self.on_change is not None:
                self.on_change()
        return {"ok": True, **self.values}


def _call(kind: str, unit: str, *, confirmed: bool = True) -> Call:
    return Call(call_id=f"0000abcd-{1 if kind == 'ring' else 2}", kind=kind,
                state="ringing" if kind == "ring" else "viewing", unit=unit, attribution="caller_frame",
                answered_by=None, end_reason=None, media_unit_confirmed=confirmed)


def _station(api: _Api, saved: dict[str, dict[str, int]] | None = None) -> tuple[Any, PictureMemory]:
    """An entry with its loaded picture memory, as setup leaves it."""

    _Store.saved = {"units": saved} if saved is not None else None
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    entry.runtime_data.calls = C300XCallRegistry()  # type: ignore[attr-defined]
    hass = SimpleNamespace(data={}, config_entries=SimpleNamespace(
        async_update_entry=Mock(), async_reload=Mock(), async_schedule_reload=Mock()))
    asyncio.run(async_setup_picture_memory(hass, entry))
    memory = hass.data[DOMAIN][DATA_PICTURE_MEMORY][entry.entry_id]
    entry.hass = hass  # type: ignore[attr-defined]
    return entry, memory


def _showing(entry: Any, call: Call) -> None:
    entry.runtime_data.calls.calls[call.call_id] = call


def _service(entry: Any, monkeypatch: pytest.MonkeyPatch, unit: str | None = None) -> Any:
    monkeypatch.setattr(service_module, "_target_for_call", lambda _hass, _call: ServiceTarget(entry, unit))
    handlers = service_module._C300XServiceHandlers(entry.hass)
    return lambda **data: handlers.async_camera_picture(SimpleNamespace(data=data))  # type: ignore[arg-type]


def test_a_confirmed_change_is_kept_for_the_unit_and_a_refused_one_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _Api()
    entry, memory = _station(api)
    options, data = dict(entry.options), dict(entry.data)
    _showing(entry, _call("view", "21"))
    memory.begin("view")
    camera_picture = _service(entry, monkeypatch)

    async def _run() -> None:
        assert await camera_picture() == STATION
        assert await camera_picture(control="brightness", value=70) == {**STATION, "brightness": 70}
        api.refuse.add("contrast")
        with pytest.raises(HomeAssistantError, match="picture_not_applied"):
            await camera_picture(control="contrast", value=90)

    asyncio.run(_run())
    assert _Store.saved == {"units": {"21": {"brightness": 70}}}
    with patch.object(memory.store, "async_delay_save") as save:
        memory.note("brightness", 70, {})
        save.assert_not_called()
        memory.note("brightness", 80, {})
        save.assert_called_once()
    # Kept in the store, not in the entry: nothing reloads it.
    assert (entry.options, entry.data) == (options, data)
    for method in vars(entry.hass.config_entries).values():
        method.assert_not_called()


@pytest.mark.parametrize("change", ["unit", "session", "both"])
def test_picture_reply_cannot_follow_a_replacement_video(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    api = _Api()
    entry, memory = _station(api)
    _showing(entry, _call("ring", "20"))
    memory.begin("ring")

    def replace_video() -> None:
        if change != "session":
            _showing(entry, _call("ring", "21"))
        if change != "unit":
            memory.begin("ring")

    api.on_change = replace_video
    asyncio.run(_service(entry, monkeypatch)(control="brightness", value=90))
    assert memory.values == {} and _Store.saved is None
    assert memory.start is None
    memory.begin("ring")
    asyncio.run(memory.async_apply(api, memory.session))
    assert api.picture == [("brightness", 90)]


def test_a_change_without_a_confirmed_unit_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _Api()
    entry, memory = _station(api)
    _showing(entry, _call("view", "21", confirmed=False))
    memory.begin("view")
    asyncio.run(_service(entry, monkeypatch)(control="brightness", value=70))
    assert memory.values == {} and _Store.saved is None


def _camera(entry: Any) -> tuple[C300XDoorbellCamera, dict[str, Any]]:
    camera = C300XDoorbellCamera(entry)
    scheduled: dict[str, Any] = {}

    def _create(_hass: Any, coro: Any, *, key: str | None = None) -> None:
        if key in scheduled:
            scheduled[key].close()
        scheduled[key] = coro  # type: ignore[index]

    def _cancel(key: str) -> None:
        # Kept, not closed: a test may still run what the camera dropped.
        scheduled.pop(key, None)

    camera.hass = entry.hass
    camera._background_tasks.create = _create  # type: ignore[method-assign]
    camera._background_tasks.cancel = _cancel  # type: ignore[method-assign]
    camera._async_write_ha_state_if_ready = lambda: None  # type: ignore[method-assign]
    camera._apply_status({"available": True, "window_available": False,
                          "bridge": {"picture_controls_supported": True, "picture_controls_scope": "ring"}})
    return camera, scheduled


def _event(camera: C300XDoorbellCamera, key: str, **data: Any) -> None:
    camera._handle_agent_event(SimpleNamespace(data={"entry_id": "entry-1", "event_type": key, **data}))


def _view_started(camera: C300XDoorbellCamera) -> None:
    _event(camera, "doorbell_view_requested", video_window_available=True, video_available=True,
           media_owner="agent", bridge={"media_owner": "agent", "media_active": True, "clients": 1})
    assert camera._last_media_state is MediaState.ON_DEMAND_ACTIVE


def _ring_started(camera: C300XDoorbellCamera) -> None:
    camera._apply_status({"available": True, "window_available": True, "media_owner": "ring",
                          "bridge": {"media_owner": "ring", "ring_call_active": True, "ring_media_active": True,
                                     "picture_controls_supported": True, "picture_controls_scope": "ring"}})
    assert camera._last_media_state is MediaState.RING_PREVIEW_ACTIVE


SAVED = {"21": {"brightness": 70, "saturation": 30}, "22": {"contrast": 90}}


def test_a_view_gets_only_its_unit_s_stored_values_once_direct_control_is_verified() -> None:
    api = _Api()
    entry, _memory = _station(api, SAVED)
    _showing(entry, _call("view", "21"))
    camera, scheduled = _camera(entry)
    _view_started(camera)
    assert api.picture == [] and set(scheduled) == {"picture_scope"}
    asyncio.run(scheduled.pop("picture_scope"))
    assert api.status_calls == 1
    assert api.picture == [(None, None), ("brightness", 70), ("saturation", 30)]


def test_a_ring_gets_its_unit_s_stored_values() -> None:
    api = _Api()
    entry, _memory = _station(api, SAVED)
    _showing(entry, _call("ring", "22"))
    camera, scheduled = _camera(entry)
    _ring_started(camera)
    asyncio.run(scheduled.pop("picture_memory"))
    assert api.picture == [(None, None), ("contrast", 90)]


@pytest.mark.parametrize("saved", [None, {"22": {"contrast": 90}}])
def test_a_unit_without_stored_values_gets_nothing(saved: dict[str, Any] | None) -> None:
    api = _Api()
    entry, _memory = _station(api, saved)
    _showing(entry, _call("view", "21"))
    camera, scheduled = _camera(entry)
    _view_started(camera)
    asyncio.run(scheduled.pop("picture_scope"))
    assert api.status_calls == 1 and api.picture == []


def test_reapplying_picture_stops_when_the_confirmed_unit_changes() -> None:
    api = _Api()
    entry, memory = _station(api, SAVED)
    _showing(entry, _call("ring", "21"))
    memory.begin("ring")
    api.on_change = lambda: _showing(entry, _call("ring", "22"))
    asyncio.run(memory.async_apply(api, memory.session))
    assert api.picture == [(None, None), ("brightness", 70)]


def test_the_end_of_the_video_stops_the_values_not_yet_set() -> None:
    api = _Api()
    entry, _memory = _station(api, SAVED)
    _showing(entry, _call("view", "21"))
    camera, scheduled = _camera(entry)
    api.on_change = lambda: _event(camera, "doorbell_media_closed")
    _view_started(camera)
    asyncio.run(scheduled.pop("picture_scope"))
    assert api.picture == [(None, None), ("brightness", 70)]


def test_a_ring_that_ends_before_its_picture_is_ready_gets_nothing() -> None:
    api = _Api()
    entry, _memory = _station(api, SAVED)
    _showing(entry, _call("ring", "21"))
    camera, scheduled = _camera(entry)
    _ring_started(camera)
    task = scheduled["picture_memory"]
    camera._apply_status({"available": True, "window_available": False, "media_owner": "idle",
                          "bridge": {"media_owner": "idle", "picture_controls_supported": True}})
    assert "picture_memory" not in scheduled
    _ring_started(camera)  # The next ring has its own.
    scheduled.pop("picture_memory").close()
    asyncio.run(task)  # Had the first ring's apply not been cancelled in time.
    assert api.picture == []


def test_reset_in_a_video_forgets_the_unit_and_puts_back_the_station_s_values(
        monkeypatch: pytest.MonkeyPatch) -> None:
    api = _Api()
    entry, memory = _station(api, SAVED)
    _showing(entry, _call("view", "21"))
    camera, scheduled = _camera(entry)
    _view_started(camera)
    asyncio.run(scheduled.pop("picture_scope"))
    api.picture.clear()
    assert asyncio.run(_service(entry, monkeypatch)(reset=True)) == STATION
    assert api.picture == [(None, None), ("brightness", 50), ("saturation", 50)]
    assert _Store.saved == {"units": {"22": {"contrast": 90}}} and memory.values == {"22": {"contrast": 90}}


def test_reset_without_a_video_only_forgets(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _Api()
    entry, memory = _station(api, SAVED)
    assert memory.session is None
    assert asyncio.run(_service(entry, monkeypatch, unit="21")(reset=True)) == {}
    assert api.picture == []
    assert _Store.saved == {"units": {"22": {"contrast": 90}}}


def test_a_reload_keeps_the_memory_and_removal_deletes_the_store() -> None:
    api = _Api()
    entry, memory = _station(api, SAVED)
    memory.begin("view")
    _Store.saved = None
    asyncio.run(async_setup_picture_memory(entry.hass, entry))
    assert entry.hass.data[DOMAIN][DATA_PICTURE_MEMORY][entry.entry_id] is memory
    assert memory.values == SAVED
    asyncio.run(async_remove_picture_memory(entry.hass, entry.entry_id))
    assert _Store.removed and entry.entry_id not in entry.hass.data[DOMAIN][DATA_PICTURE_MEMORY]
