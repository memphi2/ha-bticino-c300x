from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x.api import C300XAgentApiError
from custom_components.bticino_c300x.const import SMARTPHONE_FORWARDING_MODES
from custom_components.bticino_c300x.select import C300XSmartphoneForwardingModeSelect
from custom_components.bticino_c300x.switch import (
    AUTH_SWITCHES,
    FIREWALL_SWITCHES,
    MQTT_SWITCHES,
    C300XAnsweringMachineSwitch,
    C300XAuthConfigSwitch,
    C300XFirewallPatchSwitch,
    C300XGuiFunctionPatchSwitch,
    C300XMaintenanceSshSwitch,
    C300XMqttBridgeSwitch,
)


class _DownApi:
    """An agent that is not reachable: every call fails like the real client."""

    def __getattr__(self, name: str) -> Any:
        async def fail(*_args: Any, **_kwargs: Any) -> None:
            raise C300XAgentApiError("agent unreachable at 192.0.2.10")

        return fail


def _firewall_switch(entry: Any) -> C300XFirewallPatchSwitch:
    return C300XFirewallPatchSwitch(entry, FIREWALL_SWITCHES["firewall_patch"])


def _ipv6_firewall_switch(entry: Any) -> C300XFirewallPatchSwitch:
    return C300XFirewallPatchSwitch(entry, FIREWALL_SWITCHES["ipv6_firewall_patch"])


def _native_mqtt_switch(entry: Any) -> C300XMqttBridgeSwitch:
    return C300XMqttBridgeSwitch(entry, MQTT_SWITCHES["native"])


def _legacy_mqtt_switch(entry: Any) -> C300XMqttBridgeSwitch:
    return C300XMqttBridgeSwitch(entry, MQTT_SWITCHES["legacy"])


def _no_auth_switch(entry: Any) -> C300XAuthConfigSwitch:
    return C300XAuthConfigSwitch(entry, AUTH_SWITCHES["maintenance_no_auth"])


def _mdns_switch(entry: Any) -> C300XAuthConfigSwitch:
    return C300XAuthConfigSwitch(entry, AUTH_SWITCHES["maintenance_mdns_discovery"])


def _maintenance_no_auth_switch(entry: Any) -> C300XAuthConfigSwitch:
    return C300XAuthConfigSwitch(entry, AUTH_SWITCHES["maintenance_no_auth_access"])


def _is_switch(entity: Any, key: str) -> bool:
    """Whether the entity is the described switch with this unique-id suffix."""

    return getattr(getattr(entity, "entity_description", None), "key", None) == key



def _entry() -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        title="C300X",
        data={"station_id": "c300x-0123456789ab"},
        options={},
        runtime_data=SimpleNamespace(
            api=_DownApi(),
            agent_info={"model": "C300X"},
            capabilities={"maintenance": {"supported": True}},
            connection_state=SimpleNamespace(available=True),
        ),
    )


def _silent(entity: Any) -> Any:
    entity.async_write_ha_state = lambda: None
    return entity


@pytest.mark.parametrize(
    ("entity", "call", "message"),
    [
        (
            lambda e: C300XSmartphoneForwardingModeSelect(e),
            lambda x: x.async_select_option(SMARTPHONE_FORWARDING_MODES[0]),
            "forwarding",
        ),
        (
            lambda e: C300XAnsweringMachineSwitch(e),
            lambda x: x.async_turn_on(),
            "answering machine",
        ),
        (
            lambda e: C300XMaintenanceSshSwitch(e),
            lambda x: x.async_turn_on(),
            "SSH",
        ),
    ],
    ids=["forwarding", "answering-machine", "ssh"],
)
def test_an_unreachable_agent_is_reported_as_a_home_assistant_error(entity, call, message) -> None:
    built = _silent(entity(_entry()))

    with pytest.raises(HomeAssistantError, match=message) as raised:
        asyncio.run(call(built))

    # No internal address in the text the user sees.
    assert "192.0.2.10" not in str(raised.value)
    assert isinstance(raised.value.__cause__, C300XAgentApiError)


@pytest.mark.parametrize(
    "switch",
    [
        C300XGuiFunctionPatchSwitch,
        _firewall_switch,
        _ipv6_firewall_switch,
        _native_mqtt_switch,
        _legacy_mqtt_switch,
        _no_auth_switch,
        _mdns_switch,
        _maintenance_no_auth_switch,
    ],
)
@pytest.mark.parametrize("action", ["async_turn_on", "async_turn_off"])
def test_maintenance_switches_report_an_unreachable_agent_as_a_home_assistant_error(
    switch, action
) -> None:
    built = _silent(switch(_entry()))

    with pytest.raises(HomeAssistantError, match="^C300X .* failed$") as raised:
        asyncio.run(getattr(built, action)())

    assert "192.0.2.10" not in str(raised.value)
    assert isinstance(raised.value.__cause__, C300XAgentApiError)
