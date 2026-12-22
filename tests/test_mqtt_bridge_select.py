"""The MQTT bridge select: one of off, the agent's own bridge or the legacy one."""

from __future__ import annotations

import asyncio

from custom_components.bticino_c300x.select_mqtt import C300XMqttBridgeSelect
from tests.test_switch import _FakeEntry, _FakeRuntimeData

_MQTT = {"supported": True, "mqtt_status": True, "mqtt_config": True,
         "legacy_mqtt_status": True, "legacy_mqtt_config": True}


def _select(native: bool = False, legacy: bool = False) -> C300XMqttBridgeSelect:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={"maintenance": dict(_MQTT)}))
    entry.runtime_data.api.mqtt_enabled = native
    entry.runtime_data.api.legacy_mqtt_enabled = legacy
    return C300XMqttBridgeSelect(entry)  # type: ignore[arg-type]


def test_the_select_shows_the_bridge_that_runs() -> None:
    for native, legacy, shown in ((False, False, "off"), (True, False, "native"), (False, True, "legacy")):
        select = _select(native, legacy)
        assert select.current_option is None
        asyncio.run(select.async_update())
        assert select.current_option == shown


def test_choosing_a_bridge_turns_it_on_and_off_turns_the_running_one_off() -> None:
    select = _select(legacy=True)
    api = select._entry.runtime_data.api
    asyncio.run(select.async_update())

    asyncio.run(select.async_select_option("native"))
    assert select.current_option == "native"
    asyncio.run(select.async_select_option("off"))
    assert select.current_option == "off"
    asyncio.run(select.async_select_option("legacy"))
    assert select.current_option == "legacy"
    asyncio.run(select.async_select_option("off"))

    assert api.mqtt_enabled_sets == [True, False]
    assert api.legacy_mqtt_enabled_sets == [True, False]
    assert select.current_option == "off"


def test_the_select_carries_both_bridges_facts() -> None:
    select = _select(native=True)
    asyncio.run(select.async_update())
    attributes = select.extra_state_attributes
    assert attributes["connected"] is True
    assert attributes["event_topic"] == "Bticino/tx"
    assert attributes["legacy_installed"] is False
    assert attributes["legacy_script_path"] == "/etc/tcpdump2mqtt/TcpDump2Mqtt.sh"
    assert attributes["legacy_flexisip_reference_state"] == "legacy_mqtt_patch"
    assert attributes["legacy_watchdog"] is True


def test_an_unreachable_agent_clears_the_shown_bridge() -> None:
    select = _select(native=True)
    asyncio.run(select.async_update())
    assert (select.available, select.current_option) == (True, "native")

    select._entry.runtime_data.api.mqtt_status_error = True
    asyncio.run(select.async_update())
    assert (select.available, select.current_option) == (False, None)
    assert select.extra_state_attributes["connected"] is None


def test_the_select_is_a_disabled_setting_without_the_maintenance_actions_unavailable() -> None:
    select = _select()
    assert select.entity_registry_enabled_default is False
    assert select.entity_category == "config"
    assert select.options == ["off", "native", "legacy"]
    select._entry.runtime_data.capabilities = {"maintenance": {"supported": True}}
    asyncio.run(select.async_update())
    assert select.available is False
    assert select._entry.runtime_data.api.mqtt_status_reads == 0


def test_the_platform_adds_the_select_without_asking_the_station() -> None:
    from custom_components.bticino_c300x import select as select_platform

    select = _select()
    entities: list[object] = []
    asyncio.run(select_platform.async_setup_entry(None, select._entry, entities.extend))  # type: ignore[arg-type]
    assert [type(entity) for entity in entities] == [C300XMqttBridgeSelect]
    assert select._entry.runtime_data.api.mqtt_status_reads == 0


def test_the_replaced_mqtt_switches_leave_the_registry(monkeypatch) -> None:
    from types import SimpleNamespace

    import homeassistant.helpers.entity_registry as er

    from custom_components.bticino_c300x import runtime_manager
    from custom_components.bticino_c300x.const import DOMAIN

    retired = {
        "sensor": ("device_load", "wifi_link_rate", "agent_diagnostics"),
        "button": ("remove_agent", "stop_doorbell_video"),
        "switch": (
            "legacy_mqtt_bridge", "legacy_tcpdump2mqtt_bridge", "maintenance_ssh",
            "maintenance_no_auth", "maintenance_no_auth_access", "maintenance_mdns_discovery",
            "gui_function_patch", "firewall_patch", "ipv6_firewall_patch", "homeassistant_media_user_setup",
        ),
    }
    registered = {
        (domain, DOMAIN, f"c300x-0123456789ab_{key}"): f"{domain}.door_{key}"
        for domain, keys in retired.items() for key in keys
    }
    expected = set(registered.values())
    registered[("sensor", DOMAIN, "c300x-0123456789ab_wifi_signal")] = "sensor.door_wifi"
    removed: list[str] = []
    states: list[str] = []
    entry = _FakeEntry()
    owner = "another-entry"
    monkeypatch.setattr(er, "async_get", lambda _hass: SimpleNamespace(
        async_get_entity_id=lambda *key: registered.get(key), async_remove=removed.append,
        async_get=lambda _: SimpleNamespace(config_entry_id=owner),
    ))
    hass = SimpleNamespace(states=SimpleNamespace(async_remove=states.append))
    runtime_manager._async_remove_replaced_entities(hass, entry)  # type: ignore[arg-type]
    assert not removed and not states
    owner = entry.entry_id
    runtime_manager._async_remove_replaced_entities(hass, entry)  # type: ignore[arg-type]
    assert set(removed) == set(states) == expected


def test_without_the_maintenance_actions_the_platform_adds_no_select() -> None:
    from custom_components.bticino_c300x import select as select_platform

    select = _select()
    select._entry.runtime_data.capabilities = {}
    entities: list[object] = []
    asyncio.run(select_platform.async_setup_entry(None, select._entry, entities.extend))  # type: ignore[arg-type]
    assert entities == []
