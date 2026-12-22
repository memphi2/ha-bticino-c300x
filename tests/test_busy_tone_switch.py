"""The soft busy tone switch and its agent contract."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from test_switch import _FakeEntry as _SwitchEntry
from test_switch import _FakeRuntimeData as _SwitchRuntimeData

from custom_components.bticino_c300x._api_device import _ApiDeviceMixin
from custom_components.bticino_c300x._api_normalize import normalize_busy_tone
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiError,
    C300XAgentApiResponseError,
)
from custom_components.bticino_c300x.switch import (
    async_setup_entry as async_setup_switches,
)
from custom_components.bticino_c300x.switch_busy_tone import C300XSoftBusyToneSwitch

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

STOCK = {"ok": True, "supported": True, "soft": False}
SOFT = {"ok": True, "supported": True, "soft": True}


def test_the_response_needs_both_flags() -> None:
    assert normalize_busy_tone(SOFT) == {"supported": True, "soft": True}
    for bad in (None, [], {"ok": False}, {"ok": True, "soft": True}, {**SOFT, "soft": "on"}):
        with pytest.raises(C300XAgentApiResponseError):
            normalize_busy_tone(bad)


def test_the_api_reads_and_sets_the_tone() -> None:
    api = object.__new__(_ApiDeviceMixin)
    api._request_json = AsyncMock(return_value=STOCK)
    assert asyncio.run(api.async_busy_tone_status()) == {"supported": True, "soft": False}
    api._request_json.assert_awaited_with("GET", "/api/v1/station/busy-tone")
    api._request_json.return_value = SOFT
    assert asyncio.run(api.async_set_busy_tone(True))["soft"] is True
    api._request_json.assert_awaited_with("POST", "/api/v1/station/busy-tone", json_data={"soft": True})


def _switch(capabilities: dict[str, Any] | None = None) -> tuple[Any, C300XSoftBusyToneSwitch]:
    entry = _SwitchEntry(runtime_data=_SwitchRuntimeData(
        capabilities={"busy_tone": {"supported": True}} if capabilities is None else capabilities))
    api = entry.runtime_data.api
    api.async_busy_tone_status = AsyncMock(return_value=normalize_busy_tone(STOCK))
    api.async_set_busy_tone = AsyncMock(return_value=normalize_busy_tone(SOFT))
    switch = C300XSoftBusyToneSwitch(entry)  # type: ignore[arg-type]
    switch.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    return entry, switch


@pytest.mark.parametrize(("capabilities", "offered"), [
    ({"busy_tone": {"supported": True}}, True),
    ({"busy_tone": {"supported": False}}, False),
    ({}, False),
])
def test_the_switch_is_offered_where_the_station_has_a_tone_to_replace(capabilities, offered) -> None:
    entry, _ = _switch(capabilities)
    entities: list[Any] = []
    asyncio.run(async_setup_switches(None, entry, entities.extend))  # type: ignore[arg-type]
    assert any(isinstance(entity, C300XSoftBusyToneSwitch) for entity in entities) is offered


def test_the_switch_shows_the_station_tone_and_turns_the_soft_one_on() -> None:
    entry, switch = _switch()
    assert switch.entity_category is EntityCategory.CONFIG and switch.should_poll is False
    asyncio.run(switch.async_update())
    assert switch.is_on is False and switch.available
    asyncio.run(switch.async_turn_on())
    entry.runtime_data.api.async_set_busy_tone.assert_awaited_with(True)
    assert switch.is_on is True


def _agent_error(status: int, code: str) -> C300XAgentApiError:
    client = C300XAgentApi(object(), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    try:
        client._raise_for_agent_status(status, f'{{"ok":false,"error":"{code}"}}', "/api/v1/station/busy-tone")
    except C300XAgentApiError as err:
        return err
    raise AssertionError("no error raised")


@pytest.mark.parametrize(("error", "key"), [
    (_agent_error(409, "overlay_held"), "soft_busy_tone_held"),
    (_agent_error(409, "overlay_takeover_pending"), "soft_busy_tone_held"),
    (_agent_error(500, "overlay_failed"), "soft_busy_tone_failed"),
    (C300XAgentApiError("offline"), "soft_busy_tone_failed"),
])
def test_a_refused_change_keeps_the_switch_and_says_why(error, key) -> None:
    entry, switch = _switch()
    asyncio.run(switch.async_update())
    entry.runtime_data.api.async_set_busy_tone.side_effect = error
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(switch.async_turn_on())
    assert raised.value.translation_key == key
    assert switch.is_on is False


def test_a_station_whose_tone_went_away_shows_the_switch_only_while_it_is_on() -> None:
    entry, switch = _switch()
    entry.runtime_data.api.async_busy_tone_status.return_value = {"supported": False, "soft": False}
    asyncio.run(switch.async_update())
    assert switch.available is False
    entry.runtime_data.api.async_busy_tone_status.return_value = {"supported": False, "soft": True}
    asyncio.run(switch.async_update())
    assert switch.available is True and switch.is_on is True
    entry.runtime_data.api.async_busy_tone_status.side_effect = C300XAgentApiError("offline")
    asyncio.run(switch.async_update())
    assert switch.available is False
