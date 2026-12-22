# ruff: noqa: E402

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.bticino_c300x.api import C300XAgentApiError  # noqa: E402
from custom_components.bticino_c300x.number import (  # noqa: E402
    SCAN_INTERVAL,
    C300XRingerVolumeNumber,
    async_setup_entry,
)


class _FakeApi:
    def __init__(
        self,
        *,
        volume: int | None = 3,
        fail_status: bool = False,
        fail_set: bool = False,
        set_response: dict[str, Any] | None = None,
    ) -> None:
        self.volume = volume
        self.fail_status = fail_status
        self.fail_set = fail_set
        self.set_response = set_response
        self.ringer_reads = 0
        self.volume_sets: list[int] = []

    async def async_ringer_status(self) -> dict[str, Any]:
        self.ringer_reads += 1
        if self.fail_status:
            raise C300XAgentApiError("offline")
        return {"muted": False, "volume": self.volume}

    async def async_set_ringer_volume(self, volume: int) -> dict[str, Any]:
        self.volume_sets.append(volume)
        if self.fail_set:
            raise C300XAgentApiError("not applied")
        if self.set_response is not None:
            return self.set_response
        self.volume = volume
        return {"volume": volume}


@dataclass
class _FakeConnectionState:
    available: bool = True


@dataclass
class _FakeRuntimeData:
    capabilities: dict[str, Any] = field(
        default_factory=lambda: {"ringer": {"supported": True, "volume": True}}
    )
    api: _FakeApi = field(default_factory=_FakeApi)
    connection_state: _FakeConnectionState = field(default_factory=_FakeConnectionState)


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    runtime_data: _FakeRuntimeData = field(default_factory=_FakeRuntimeData)
    # A set-up 3.1 entry: the config flow stored the station id.
    data: dict[str, Any] = field(default_factory=lambda: {"station_id": "c300x-0123456789ab"})


def test_number_setup_adds_supported_entity_after_initial_refresh() -> None:
    entry = _FakeEntry()
    added: list[list[Any]] = []

    asyncio.run(async_setup_entry("hass", entry, added.append))  # type: ignore[arg-type]

    assert len(added) == 1
    entity = added[0][0]
    assert isinstance(entity, C300XRingerVolumeNumber)
    assert entry.runtime_data.api.ringer_reads == 1
    assert entity.native_value == 3


@pytest.mark.parametrize("indoor", [10, False, "3", 11, None])
def test_call_numbers_use_only_confirmed_gui_levels(indoor: Any) -> None:
    from custom_components.bticino_c300x.api import C300XAgentApi

    entry = _FakeEntry()
    api = C300XAgentApi(None, "http://agent.local", "token")
    entry.runtime_data.api = api
    outside, inside = "outdoor_call_volume", "indoor_call_volume"
    request = api._request_json = AsyncMock(side_effect=[
        {"ok": True, outside: 0, inside: indoor, "volume": 5, "sip_call_volume": 4},
        {"ok": True, outside: 7},
        {"ok": True, inside: 6},
        {"ok": True, inside: 4, outside: 2},
    ])
    added: list[Any] = []
    asyncio.run(async_setup_entry("hass", entry, added.extend))
    assert [entity.native_value for entity in added] == ([5, 0, 10] if indoor == 10 else [5, 0])
    assert request.await_count == 1
    call = added[1]
    assert call.translation_key == outside
    assert all(entity.entity_category == "config" for entity in added[1:])
    asyncio.run(call.async_set_native_value(7))
    assert request.await_args.kwargs["json_data"] == {outside: 7}
    assert call.native_value == 7
    with pytest.raises(HomeAssistantError):
        asyncio.run(call.async_set_native_value(6))
    assert not call.available
    with pytest.raises(HomeAssistantError):
        asyncio.run(call.async_set_native_value(2.5))
    for entity in added[1:]:
        asyncio.run(entity.async_update())
    assert request.await_count == 4
    assert request.await_args.args == ("GET", "/api/v1/ringer?call_volumes=1")
    assert call.available and call.native_value == 2
    if indoor == 10:
        assert added[2].translation_key == inside and added[2].native_value == 4


def test_shared_call_poll_budget_and_external_levels(monkeypatch):
    async def run():
        clock = 0
        monkeypatch.setattr("custom_components.bticino_c300x.number.monotonic", lambda: clock)
        entry = _FakeEntry()
        api = entry.runtime_data.api
        outside, inside = "outdoor_call_volume", "indoor_call_volume"
        api.async_ringer_status = AsyncMock(return_value={"volume": 4, outside: 2, inside: 5})
        read = api.async_call_volumes = AsyncMock(return_value={outside: 2, inside: 5})
        added = []
        await async_setup_entry("hass", entry, added.extend)
        _, front, room = added
        for entity in (front, room):
            entity.async_schedule_update_ha_state = Mock()
            assert entity.should_poll
        for clock in range(60, 3601, 60):
            for entity in (front, room):
                if entity.should_poll and clock % SCAN_INTERVAL.total_seconds() == 0:
                    await entity.async_update()
        assert read.await_count == 12
        for kind in ("call_ended", "intercom_call"):
            read.return_value = {outside: 8, inside: 0}
            event = SimpleNamespace(data={
                "entry_id": entry.entry_id, "event_type": kind, "data": {"phase": "ended"},
            })
            for entity in (front, room):
                entity._call_changed(event)
                entity.async_schedule_update_ha_state.assert_called_once_with(force_refresh=True)
                entity.async_schedule_update_ha_state.reset_mock()
                await entity.async_update()
            assert (front.native_value, room.native_value) == (8, 0)
        assert read.await_count == 14
        entry.runtime_data.connection_state.available = False
        for entity in (front, room):
            entity._handle_c300x_connection_state_changed(entry.entry_id)
            await entity.async_update()
            assert not entity.available
        assert read.await_count == 14
        entry.runtime_data.connection_state.available = True
        read.return_value = {outside: 4, inside: 9}
        await asyncio.gather(front.async_update(), room.async_update())
        assert (front.native_value, room.native_value) == (4, 9)
        assert read.await_count == 15

        async def end_during_read():
            front._call_changed(SimpleNamespace(data={"entry_id": entry.entry_id, "event_type": "call_ended"}))
            read.side_effect = None
            read.return_value = {outside: 1, inside: 3}
            return {outside: 4, inside: 9}

        clock += 300
        read.side_effect = end_during_read
        await front.async_update()
        await room.async_update()
        assert (front.native_value, room.native_value) == (1, 3)
        assert read.await_count == 17

    asyncio.run(run())


def test_number_setup_skips_legacy_boolean_ringer_capability() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(capabilities={"ringer": True})
    )
    added: list[list[Any]] = []

    asyncio.run(async_setup_entry("hass", entry, added.append))  # type: ignore[arg-type]

    assert added == []
    assert entry.runtime_data.api.ringer_reads == 0


@pytest.mark.parametrize("value", [0, 4, 10])
def test_ringer_volume_number_sets_volume(value: int) -> None:
    entry = _FakeEntry()
    entity = C300XRingerVolumeNumber(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_set_native_value(value))

    assert entry.runtime_data.api.volume_sets == [value]
    assert entity.native_value == value
    assert entity.available is True


def test_ringer_volume_number_does_not_keep_unconfirmed_set_value() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(api=_FakeApi(set_response={"raw": "*#*1##"}))
    )
    entity = C300XRingerVolumeNumber(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_set_native_value(8))

    assert entry.runtime_data.api.volume_sets == [8]
    assert entity.native_value is None
    assert entity.available is False


def test_ringer_volume_number_refreshes_actual_value_after_set_failure() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(api=_FakeApi(volume=3, fail_set=True))
    )
    entity = C300XRingerVolumeNumber(entry)  # type: ignore[arg-type]

    with pytest.raises(HomeAssistantError):
        asyncio.run(entity.async_set_native_value(8))

    assert entry.runtime_data.api.volume_sets == [8]
    assert entry.runtime_data.api.ringer_reads == 1
    assert entity.native_value == 3
    assert entity.available is True
    assert entity.wrote_state is True


@pytest.mark.parametrize("value", [-1, 11, 10.5, "invalid"])
def test_ringer_volume_number_rejects_invalid_volume(value: Any) -> None:
    entry = _FakeEntry()
    entity = C300XRingerVolumeNumber(entry)  # type: ignore[arg-type]

    with pytest.raises(HomeAssistantError):
        asyncio.run(entity.async_set_native_value(value))  # type: ignore[arg-type]

    assert entry.runtime_data.api.volume_sets == []


def test_ringer_volume_event_updates_number() -> None:
    entity = C300XRingerVolumeNumber(_FakeEntry())  # type: ignore[arg-type]

    entity._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": "entry-1",
                "event_type": "ringer_volume_changed",
                "volume": 7,
            }
        )
    )

    assert entity.native_value == 7
    assert entity.available is True


def test_ringer_volume_number_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=_FakeApi(fail_status=True)))
    entity = C300XRingerVolumeNumber(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.native_value is None
