"""The station's Hang up button ends its live intercom call."""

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

from custom_components.bticino_c300x import intercom_hangup_button as hangup_module
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XStationBusyError,
)
from custom_components.bticino_c300x.button import async_setup_entry
from custom_components.bticino_c300x.capabilities import (
    intercom_call_supported,
    intercom_hangup_supported,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.intercom_hangup_button import (
    C300XIntercomHangupButton,
)
from tests.test_api import _QueuedSession
from tests.test_button import _FakeEntry, _FakeHass, _FakeRuntimeData
from tests.test_event_entity import _expected_info

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
HANGUP = {"supported": True, "call": True, "hangup": True}
EXCEPTIONS = ("intercom_hangup_no_call", "intercom_hangup_busy", "intercom_hangup_failed")


def _buttons(capabilities: dict[str, Any]) -> list[C300XIntercomHangupButton]:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=capabilities, api=AsyncMock()))
    added: list[Any] = []
    asyncio.run(async_setup_entry(_FakeHass(), entry, added.extend))  # type: ignore[arg-type]
    return [entity for entity in added if isinstance(entity, C300XIntercomHangupButton)]


def test_the_hangup_capability_is_its_own_flag() -> None:
    assert intercom_hangup_supported({"intercom_calls": HANGUP})
    assert intercom_call_supported({"intercom_calls": HANGUP})
    for value in (True, {"supported": True, "call": True}, {"supported": False, "hangup": True},
                  {"supported": True, "hangup": "true"}, None):
        assert not intercom_hangup_supported({"intercom_calls": value})


def test_one_hangup_button_on_the_station_only_with_the_capability() -> None:
    [button] = _buttons({"intercom_calls": HANGUP})
    assert button.unique_id == "c300x-0123456789ab_intercom_hangup"
    assert button.device_info == _expected_info()
    assert (button.translation_key, button.has_entity_name, button.entity_category) == ("intercom_hangup", True, None)
    assert _buttons({"intercom_calls": {"supported": True, "call": True}}) == []
    assert _buttons({"intercom_calls": True}) == []
    assert _buttons({}) == []


def test_available_whenever_the_agent_is_connected() -> None:
    """Also after a restart or a reload in a live call, which HA's own view misses.

    The station knows whether a call is live: a press without one is refused
    (``intercom_hangup_no_call``, below), and no timer ends the button.
    """

    [button] = _buttons({"intercom_calls": HANGUP})
    assert button.available is True, "no intercom event needed"
    assert not hasattr(button, "_agent_event") and not hasattr(hangup_module, "STALE_SECONDS")
    button._entry.runtime_data.connection_state.available = False
    assert button.available is False, "agent away"


def test_pressing_asks_the_station_to_hang_up() -> None:
    [button] = _buttons({"intercom_calls": HANGUP})
    api = button._entry.runtime_data.api
    api.async_intercom_hangup.return_value = {"ok": True, "kind": "internal"}
    asyncio.run(button.async_press())
    api.async_intercom_hangup.assert_awaited_once_with()


@pytest.mark.parametrize(("error", "key"), [
    (C300XAgentApiConnectionError("409", http_status=409, agent_state="no_intercom_call"), "intercom_hangup_no_call"),
    (C300XStationBusyError("409"), "intercom_hangup_busy"),
    (C300XAgentApiConnectionError("503", http_status=503, agent_state="own_where_unknown"),
     "intercom_call_own_address_unknown"),
    (C300XAgentApiConnectionError("502", http_status=502, agent_state="command_refused"), "intercom_hangup_failed"),
    (C300XAgentApiConnectionError("timed out"), "intercom_hangup_failed"),
    (C300XAgentApiError("other"), "intercom_hangup_failed"),
])
def test_a_refusal_raises_its_translated_error(error: Exception, key: str) -> None:
    [button] = _buttons({"intercom_calls": HANGUP})
    button._entry.runtime_data.api.async_intercom_hangup.side_effect = error
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())
    assert (raised.value.translation_domain, raised.value.translation_key) == (DOMAIN, key)
    assert raised.value.__cause__ is error


@pytest.mark.parametrize(("status", "code", "key"), [
    (502, "openwebnet_busy", "intercom_hangup_busy"),
    (502, "command_refused", "intercom_hangup_failed"),
    (502, "openwebnet_command_timeout", "intercom_hangup_failed"),
    (500, "openwebnet_busy", "intercom_hangup_failed"),
])
def test_hangup_reports_the_bus_refusal_without_retry(status: int, code: str, key: str) -> None:
    [button] = _buttons({"intercom_calls": HANGUP})
    session = _QueuedSession([(status, json.dumps({"ok": False, "error": code}))])
    button._entry.runtime_data.api = C300XAgentApi(
        session, "http://agent.local:8080", "agent-token"  # type: ignore[arg-type]
    )

    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())

    [request] = session.requests
    assert request["args"] == ("POST", "http://agent.local:8080/api/v1/intercom/actions/hangup")
    assert request["kwargs"]["json"] == {}
    cause = raised.value.__cause__
    assert isinstance(cause, C300XAgentApiConnectionError)
    assert (cause.http_status, cause.agent_state) == (status, code)
    assert (raised.value.translation_domain, raised.value.translation_key) == (DOMAIN, key)


def test_the_client_posts_the_hangup_and_maps_the_refusals() -> None:
    session = _QueuedSession([(200, '{"ok":true,"kind":"internal"}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_intercom_hangup()) == {"ok": True, "kind": "internal"}
    [request] = session.requests
    assert request["args"] == ("POST", "http://agent.local:8080/api/v1/intercom/actions/hangup")
    assert request["kwargs"]["json"] == {}
    path = "/api/v1/intercom/actions/hangup"
    with pytest.raises(C300XStationBusyError):
        api._raise_for_agent_status(409, '{"ok":false,"error":"station_busy"}', path)
    for status, body, state in (
        (409, '{"ok":false,"error":"no_intercom_call"}', "no_intercom_call"),
        (503, '{"ok":false,"error":"own_where_unknown"}', "own_where_unknown"),
        (502, '{"ok":false,"error":"command_refused"}', "command_refused"),
    ):
        with pytest.raises(C300XAgentApiConnectionError) as raised:
            api._raise_for_agent_status(status, body, path)
        assert raised.value.agent_state == state


def test_name_icon_and_errors_exist_in_every_language() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["button"]["intercom_hangup"]["default"] == "mdi:phone-hangup"
    for path in (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        assert texts["entity"]["button"]["intercom_hangup"]["name"], path.name
        for key in EXCEPTIONS:
            assert texts["exceptions"][key]["message"], (path.name, key)
