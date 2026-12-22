"""The station's General call and Pager buttons: the station calls every indoor unit."""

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

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
    C300XStationBusyError,
)
from custom_components.bticino_c300x.button import async_setup_entry
from custom_components.bticino_c300x.capabilities import (
    intercom_call_every_unit_supported,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.intercom_every_unit_button import (
    C300XIntercomEveryUnitButton,
)
from tests.test_api import _QueuedSession
from tests.test_button import _FakeEntry, _FakeHass, _FakeRuntimeData
from tests.test_event_entity import _expected_info

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
STATION = "c300x-0123456789ab"
EVERY = {"supported": True, "call": True, "call_general": True, "call_pager": True}


def _buttons(capabilities: dict[str, Any]) -> list[C300XIntercomEveryUnitButton]:
    runtime = _FakeRuntimeData(capabilities=capabilities, api=AsyncMock())
    added: list[Any] = []
    asyncio.run(async_setup_entry(_FakeHass(), _FakeEntry(runtime_data=runtime), added.extend))  # type: ignore[arg-type]
    return [entity for entity in added if isinstance(entity, C300XIntercomEveryUnitButton)]


def test_each_button_on_the_station_with_its_capability_only() -> None:
    buttons = _buttons({"intercom_calls": EVERY})
    assert [(b.unique_id, b.translation_key) for b in buttons] == [
        (f"{STATION}_intercom_general_call", "intercom_general_call"),
        (f"{STATION}_intercom_pager_call", "intercom_pager_call"),
    ]
    assert all(button.device_info == _expected_info() for button in buttons)
    assert [button.entity_registry_enabled_default for button in buttons] == [True, False]
    assert [b.translation_key for b in _buttons({"intercom_calls": {**EVERY, "call_pager": False}})] == [
        "intercom_general_call"]
    for value in ({"supported": True, "call": True}, {"supported": True, "call_general": True, "call_pager": True},
                  {**EVERY, "call_general": "true", "call_pager": 1}, True):
        assert _buttons({"intercom_calls": value}) == [], value
    assert _buttons({}) == []
    assert not intercom_call_every_unit_supported({"intercom_calls": EVERY}, "external")


@pytest.mark.parametrize("kind", ["general", "pager"])
def test_pressing_asks_the_station_to_call_every_unit(kind: str) -> None:
    [button] = [b for b in _buttons({"intercom_calls": EVERY}) if b._kind == kind]
    api = button._entry.runtime_data.api
    api.async_intercom_call_every_unit.return_value = {"ok": True, "kind": kind, "peer": None}
    asyncio.run(button.async_press())
    api.async_intercom_call_every_unit.assert_awaited_once_with(kind)


@pytest.mark.parametrize(("kind", "error", "key"), [
    ("general", C300XStationBusyError("409"), "intercom_call_busy"),
    ("general", C300XAgentApiConnectionError("404", http_status=404, agent_state="not_configured"),
     "intercom_general_not_configured"),
    ("pager", C300XAgentApiConnectionError("404", http_status=404, agent_state="not_configured"),
     "intercom_pager_not_configured"),
    ("pager", C300XAgentApiConnectionError("503", http_status=503, agent_state="own_where_unknown"),
     "intercom_call_own_address_unknown"),
    ("pager", C300XAgentApiConnectionError("503", http_status=503, agent_state="station_state_unknown"),
     "intercom_call_state_unknown"),
    ("general", C300XAgentApiConnectionError("502", http_status=502, agent_state="no_ack"), "intercom_every_unit_failed"),
    ("general", C300XAgentApiUnsupportedError("no route"), "intercom_every_unit_failed"),
    ("pager", C300XAgentApiError("other"), "intercom_every_unit_failed"),
])
def test_a_refusal_raises_its_translated_error(kind: str, error: Exception, key: str) -> None:
    [button] = [b for b in _buttons({"intercom_calls": EVERY}) if b._kind == kind]
    button._entry.runtime_data.api.async_intercom_call_every_unit.side_effect = error
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(button.async_press())
    assert (raised.value.translation_domain, raised.value.translation_key) == (DOMAIN, key)
    assert raised.value.__cause__ is error


def test_the_client_posts_the_kind_and_maps_not_configured() -> None:
    session = _QueuedSession([(200, '{"ok":true,"kind":"pager","peer":null}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_intercom_call_every_unit("pager")) == {"ok": True, "kind": "pager", "peer": None}
    [request] = session.requests
    assert request["args"] == ("POST", "http://agent.local:8080/api/v1/intercom/actions/call")
    assert request["kwargs"]["json"] == {"kind": "pager"}
    with pytest.raises(C300XAgentApiConnectionError) as raised:
        api._raise_for_agent_status(404, '{"ok":false,"error":"not_configured"}', "/api/v1/intercom/actions/call")
    assert not isinstance(raised.value, C300XAgentApiUnsupportedError)
    assert raised.value.agent_state == "not_configured"


def test_names_icons_and_errors_exist_in_every_language() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    for key in ("intercom_general_call", "intercom_pager_call"):
        assert icons["entity"]["button"][key]["default"].startswith("mdi:")
    for path in (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))):
        texts = json.loads(path.read_text(encoding="utf-8"))
        for key in ("intercom_general_call", "intercom_pager_call"):
            assert texts["entity"]["button"][key]["name"], (path.name, key)
        for key in ("intercom_general_not_configured", "intercom_pager_not_configured", "intercom_every_unit_failed"):
            message = texts["exceptions"][key]["message"]
            assert message and "{peer}" not in message, (path.name, key)
