"""The Call button of an intercom unit, internal or external: the station calls that unit."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
    C300XStationBusyError,
)
from custom_components.bticino_c300x.button import async_setup_entry
from custom_components.bticino_c300x.capabilities import (
    capability_is_supported,
    intercom_call_external_supported,
    intercom_call_supported,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.intercom_call_button import C300XIntercomCallButton
from tests.test_api import _QueuedSession
from tests.test_button import _FakeEntry, _FakeHass, _FakeRuntimeData

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
STATION = "c300x-0123456789ab"
CALL = {"supported": True, "call": True, "call_peer_kind": True}
CALL_EXTERNAL = {**CALL, "call_external": True}
EXCEPTIONS = (
    "intercom_call_busy", "intercom_call_unknown_peer", "intercom_call_ambiguous_peer",
    "intercom_call_own_address_unknown",
    "intercom_call_state_unknown", "intercom_call_failed",
)


def _buttons(capabilities: dict[str, Any], inventory: set[tuple[str, str]],
             saved: set[tuple[str, str, str]] | None = None) -> list[C300XIntercomCallButton]:
    runtime = _FakeRuntimeData(capabilities=capabilities, api=AsyncMock())
    runtime.inventory_devices = inventory  # type: ignore[attr-defined]
    runtime.saved_inventory_bindings = saved or set()  # type: ignore[attr-defined]
    entry = _FakeEntry(runtime_data=runtime)
    added: list[Any] = []
    asyncio.run(async_setup_entry(_FakeHass(), entry, added.extend))  # type: ignore[arg-type]
    return [entity for entity in added if isinstance(entity, C300XIntercomCallButton)]


def test_the_call_capability_is_the_object_form_only() -> None:
    assert intercom_call_supported({"intercom_calls": CALL})
    # Stage 1 agents report only the events; the event entity still sees them.
    assert not intercom_call_supported({"intercom_calls": True})
    assert capability_is_supported({"intercom_calls": CALL}, "intercom_calls")
    for value in ({"supported": True}, {"supported": True, "call": False},
                  {"supported": False, "call": True}, {"supported": True, "call": "true"}, None):
        assert not intercom_call_supported({"intercom_calls": value})
    assert not intercom_call_supported({})
    assert intercom_call_external_supported({"intercom_calls": CALL_EXTERNAL})
    for value in (CALL, {"supported": True, "call_external": True}, {"supported": True, "call": True,
                                                                     "call_external": "true"}, True):
        assert not intercom_call_external_supported({"intercom_calls": value})


def test_a_call_button_on_each_callable_external_intercom_unit_with_its_capability() -> None:
    """An external unit keeps its where as the archive names it: 18#2 on the public riser, or 15."""

    inventory = {
        ("internal_intercom", "18"), ("external_intercom", "18#2"), ("external_intercom", "15"),
        ("external_intercom", "18#3"), ("external_intercom", "1#2"), ("external_intercom", "28#2"),
        ("internal_intercom", "16#2"),
    }
    buttons = _buttons({"intercom_calls": CALL_EXTERNAL}, inventory)
    assert [(button.unique_id, button._peer) for button in buttons] == [
        (f"{STATION}_accessory_external_intercom_15_call", "15"),
        (f"{STATION}_accessory_external_intercom_18#2_call", "18#2"),
        (f"{STATION}_accessory_internal_intercom_18_call", "18"),
    ]
    button = buttons[1]
    assert button.device_info == DeviceInfo(identifiers={(DOMAIN, f"{STATION}:accessory:external_intercom:18#2")})
    assert (button.translation_key, button.has_entity_name, button.entity_category) == ("intercom_call", True, None)
    api = button._entry.runtime_data.api
    api.async_intercom_call.return_value = {"ok": True, "kind": "external", "peer": "18#2"}
    asyncio.run(button.async_press())
    api.async_intercom_call.assert_awaited_once_with("18#2", kind="external")
    # An agent that calls internal units only: no button on an external one.
    assert [button._peer for button in _buttons({"intercom_calls": CALL}, inventory)] == ["18"]
    uid = f"{STATION}_accessory_external_intercom_18#2_call"
    [kept] = _buttons({"intercom_calls": CALL_EXTERNAL}, set(), {("external_intercom", "18#2", uid)})
    assert kept.unique_id == uid


def test_a_call_button_on_each_callable_internal_intercom_unit_only() -> None:
    inventory = {
        ("internal_intercom", "18"), ("internal_intercom", "105"), ("internal_intercom", "13#1"),
        ("internal_intercom", "1"), ("internal_intercom", "1000"), ("internal_intercom", "28"),
        ("external_intercom", "15"), ("switchboard", "31"), ("actuator", "12"),
    }
    buttons = _buttons({"intercom_calls": CALL}, inventory)
    assert [button._peer for button in buttons] == ["105", "18"]
    button = buttons[1]
    assert button.unique_id == f"{STATION}_accessory_internal_intercom_18_call"
    assert button.device_info == DeviceInfo(identifiers={(DOMAIN, f"{STATION}:accessory:internal_intercom:18")})
    assert (button.translation_key, button.has_entity_name, button.entity_category) == ("intercom_call", True, None)
    assert button.available
    # No call capability, or only the events of stage 1: no button.
    assert _buttons({"intercom_calls": True}, inventory) == []
    assert _buttons({}, inventory) == []
    # A device not (or no longer) in the inventory gets none, unless this
    # very button was bound to it before (a setup while the agent is away).
    assert _buttons({"intercom_calls": CALL}, set()) == []
    uid = f"{STATION}_accessory_internal_intercom_18_call"
    [kept] = _buttons({"intercom_calls": CALL}, set(), {("internal_intercom", "18", uid)})
    assert kept.unique_id == uid
    assert _buttons({"intercom_calls": CALL}, set(), {("internal_intercom", "18", "other")}) == []


def test_a_station_at_the_own_address_has_a_call_button_like_any_unit() -> None:
    # Two stations at where 11 (both ring for the door): each one's archive
    # lists the other at 11, and the agent calls it there.
    [button] = _buttons({"intercom_calls": CALL}, {("internal_intercom", "11")})
    assert (button.unique_id, button.available) == (f"{STATION}_accessory_internal_intercom_11_call", True)
    api = button._entry.runtime_data.api
    api.async_intercom_call.return_value = {"ok": True, "kind": "internal", "peer": "11"}
    asyncio.run(button.async_press())
    api.async_intercom_call.assert_awaited_once_with("11", kind="internal")


def test_pressing_asks_the_station_to_call_the_unit() -> None:
    [button] = _buttons({"intercom_calls": CALL}, {("internal_intercom", "18")})
    api = button._entry.runtime_data.api
    api.async_intercom_call.return_value = {"ok": True, "kind": "internal", "peer": "18"}
    asyncio.run(button.async_press())
    api.async_intercom_call.assert_awaited_once_with("18", kind="internal")


@pytest.mark.parametrize("old_flag", [None, False, 1, "true"])
def test_no_address_only_agent_can_receive_a_button_call(old_flag: object) -> None:
    inventory = {("internal_intercom", "18"), ("external_intercom", "15")}
    caps = {"supported": True, "call": True, "call_external": True}
    old = {"intercom_calls": caps if old_flag is None else {**caps, "call_peer_kind": old_flag}}
    assert _buttons(old, inventory) == []
    for button in _buttons({"intercom_calls": CALL_EXTERNAL}, inventory):
        button._entry.runtime_data.capabilities = old
        assert not button.available
        with pytest.raises(HomeAssistantError):
            asyncio.run(button.async_press())
        button._entry.runtime_data.api.async_intercom_call.assert_not_awaited()


@pytest.mark.parametrize(("error", "key"), [
    (C300XStationBusyError("409"), "intercom_call_busy"),
    (C300XAgentApiConnectionError("404", http_status=404, agent_state="unknown_peer"), "intercom_call_unknown_peer"),
    (C300XAgentApiConnectionError("400", http_status=400, agent_state="invalid_peer"), "intercom_call_unknown_peer"),
    (C300XAgentApiConnectionError("409", http_status=409, agent_state="peer_kind_mismatch"),
     "intercom_call_unknown_peer"),
    (C300XAgentApiConnectionError("409", http_status=409, agent_state="ambiguous_peer"),
     "intercom_call_ambiguous_peer"),
    (C300XAgentApiConnectionError("409", http_status=409, agent_state="peer_inventory_incomplete"),
     "intercom_call_ambiguous_peer"),
    (C300XAgentApiConnectionError("503", http_status=503, agent_state="own_where_unknown"),
     "intercom_call_own_address_unknown"),
    (C300XAgentApiConnectionError("503", http_status=503, agent_state="station_state_unknown"),
     "intercom_call_state_unknown"),
    (C300XAgentApiConnectionError("502", http_status=502, agent_state="no_ack"), "intercom_call_failed"),
    (C300XAgentApiConnectionError("timed out"), "intercom_call_failed"),
    (C300XAgentApiUnsupportedError("no route"), "intercom_call_failed"),
    (C300XAgentApiError("other"), "intercom_call_failed"),
])
def test_a_refusal_raises_its_translated_error(error: Exception, key: str) -> None:
    [button] = _buttons({"intercom_calls": CALL}, {("internal_intercom", "18")})
    button._entry.runtime_data.api.async_intercom_call.side_effect = error
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())
    assert (raised.value.translation_domain, raised.value.translation_key) == (DOMAIN, key)
    assert raised.value.translation_placeholders["peer"] == "18"
    assert raised.value.__cause__ is error


def test_the_client_posts_the_peer_and_maps_the_agent_refusals() -> None:
    session = _QueuedSession([(200, '{"ok":true,"kind":"internal","peer":"18"}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_intercom_call("18", kind="internal")) == {"ok": True, "kind": "internal", "peer": "18"}
    [request] = session.requests
    assert request["args"] == ("POST", "http://agent.local:8080/api/v1/intercom/actions/call")
    # No legacy "peer": old agents that ignore extra fields must not be able to dial.
    assert request["kwargs"]["json"] == {"kind": "internal", "address": "18"}
    with pytest.raises(C300XAgentApiError):
        asyncio.run(api.async_intercom_call("18", kind="general"))
    assert session.requests == [request]
    for status, body, expected, state in (
        (404, '{"ok":false,"error":"unknown_peer"}', C300XAgentApiConnectionError, "unknown_peer"),
        (409, '{"ok":false,"error":"station_busy"}', C300XStationBusyError, None),
        (503, '{"ok":false,"error":"own_where_unknown"}', C300XAgentApiConnectionError, "own_where_unknown"),
        (503, '{"ok":false,"error":"station_state_unknown"}', C300XAgentApiConnectionError, "station_state_unknown"),
        (400, '{"ok":false,"error":"invalid_peer"}', C300XAgentApiConnectionError, "invalid_peer"),
        (409, '{"ok":false,"error":"ambiguous_peer"}', C300XAgentApiConnectionError, "ambiguous_peer"),
        (409, '{"ok":false,"error":"peer_kind_mismatch"}', C300XAgentApiConnectionError, "peer_kind_mismatch"),
        (502, '{"ok":false,"error":"no_ack"}', C300XAgentApiConnectionError, "no_ack"),
    ):
        with pytest.raises(expected) as raised:
            api._raise_for_agent_status(status, body, "/api/v1/intercom/actions/call")
        # An unknown peer is not a missing route.
        assert not isinstance(raised.value, C300XAgentApiUnsupportedError)
        if state is not None:
            assert raised.value.agent_state == state
    # An agent without the route stays "unsupported".
    with pytest.raises(C300XAgentApiUnsupportedError):
        api._raise_for_agent_status(404, '{"ok":false,"error":"not_found"}', "/api/v1/intercom/actions/call")


def test_name_icon_and_errors_exist_in_every_language() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["button"]["intercom_call"]["default"] == "mdi:phone-outgoing"
    for path in (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        assert texts["entity"]["button"]["intercom_call"]["name"], path.name
        for key in EXCEPTIONS:
            message = texts["exceptions"][key]["message"]
            assert message, (path.name, key)
            assert ("{peer}" in message) is (key in ("intercom_call_unknown_peer", "intercom_call_ambiguous_peer",
                                                     "intercom_call_failed")), (
                path.name, key)
