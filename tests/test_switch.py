from __future__ import annotations

import asyncio
import sys
import types
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.bticino_c300x.api import (
    C300XAgentApiConnectionError,  # noqa: E402
    C300XAgentApiUnsupportedError,  # noqa: E402
)
from custom_components.bticino_c300x.switch import (  # noqa: E402
    AUTH_SWITCHES,
    FIREWALL_SWITCHES,
    MQTT_SWITCHES,
    C300XAnsweringMachineSwitch,
    C300XAuthConfigSwitch,
    C300XFirewallPatchSwitch,
    C300XGuiFunctionPatchSwitch,
    C300XHomeAssistantMediaUserSetupSwitch,
    C300XMaintenanceSshSwitch,
    C300XMqttBridgeSwitch,
    C300XRingerMuteSwitch,
    async_setup_entry,
)
from custom_components.bticino_c300x.switch_save_images import C300XSnapshotSwitch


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



def test_config_switches_are_disabled_by_default() -> None:
    config_switch_classes = (
        C300XHomeAssistantMediaUserSetupSwitch,
        C300XMaintenanceSshSwitch,
        _firewall_switch,
        _ipv6_firewall_switch,
        _native_mqtt_switch,
        _legacy_mqtt_switch,
        _no_auth_switch,
        _mdns_switch,
        _maintenance_no_auth_switch,
    )

    for switch_class in config_switch_classes:
        assert switch_class(_FakeEntry()).entity_registry_enabled_default is False



def test_display_patch_switch_is_shown_by_default() -> None:
    # It is the way to apply or restore the Display patch by hand.
    assert C300XGuiFunctionPatchSwitch(_FakeEntry()).entity_registry_enabled_default is True


def test_snapshot_switch_changes_manager_without_device_io(monkeypatch) -> None:
    import custom_components.bticino_c300x.switch_save_images as module

    entry = _FakeEntry()
    switch = C300XSnapshotSwitch(entry)
    switch.hass = SimpleNamespace()
    states = {}
    manager = SimpleNamespace(closed=False, saves=lambda owner: states.get(owner, True))
    changes = []

    async def set_saving(owner, enabled):
        changes.append((owner, enabled))
        states[owner] = enabled

    manager.async_set_saving = set_saving
    monkeypatch.setattr(module, "get_snapshots", lambda *_: manager)
    assert switch.available
    assert switch.is_on
    asyncio.run(switch.async_turn_off())
    assert switch.is_on is False
    asyncio.run(switch.async_turn_on())
    assert switch.is_on is True
    assert changes == [("station", False), ("station", True)]
    manager.closed = True
    assert switch.available is False
    with pytest.raises(HomeAssistantError, match="unavailable"):
        asyncio.run(switch.async_turn_off())


def test_snapshot_switch_names_why_the_last_visitor_image_failed(monkeypatch) -> None:
    import custom_components.bticino_c300x.switch_save_images as module

    switch = C300XSnapshotSwitch(_FakeEntry())
    switch.hass = SimpleNamespace()
    manager = SimpleNamespace(closed=False, saves=lambda owner: True,
                              capture=SimpleNamespace(last_failure="snapshot_unavailable"))
    monkeypatch.setattr(module, "get_snapshots", lambda *_: manager)
    assert switch.extra_state_attributes == {"last_failure": "snapshot_unavailable"}
    # A null attribute reads "Unknown" in the frontend; no failure shows no row.
    manager.capture.last_failure = None
    assert switch.extra_state_attributes == {}
    monkeypatch.setattr(module, "get_snapshots", lambda *_: None)
    assert switch.extra_state_attributes == {}


pytestmark = pytest.mark.usefixtures("entity_ha_boundary")


class _FakeApi:
    def __init__(self) -> None:
        self.active_smartphone_reads = 0
        self.ringer_reads = 0
        self.ringer_sets: list[bool] = []
        self.ringer_status_error = False
        self.answering_machine_reads = 0
        self.answering_machine_sets: list[bool] = []
        self.answering_machine_status_error = False
        self.ssh_reads = 0
        self.ssh_sets: list[bool] = []
        self.ssh_status_error = False
        self.ssh_status: dict[str, Any] = {"running": True}
        self.ssh_set_error: Exception | None = None
        self.qml_patch_status_reads = 0
        self.qml_patch_actions: list[str] = []
        self.qml_patch_status_error = False
        self.firewall_status_reads = 0
        self.firewall_actions: list[str] = []
        self.firewall_supported = True
        self.firewall_config_enabled = True
        self.maintenance_config_enabled = True
        self.firewall_enable_sets: list[bool] = []
        self.ipv6_firewall_status_reads = 0
        self.ipv6_firewall_actions: list[str] = []
        self.ipv6_firewall_supported = True
        self.ipv6_firewall_config_enabled = True
        self.ipv6_firewall_enable_sets: list[bool] = []
        self.auth_config_reads = 0
        self.auth_config_error = False
        self.device_user_status_reads = 0
        self.device_user_actions: list[str] = []
        self.device_user_status_error = False
        self.no_auth_sets: list[tuple[bool, str | None, str | None, bool | None]] = []
        self.maintenance_no_auth_sets: list[bool] = []
        self.mdns_sets: list[bool] = []
        self.mqtt_status_reads = 0
        self.mqtt_enabled_sets: list[bool] = []
        self.mqtt_enabled = False
        self.mqtt_status_error = False
        self.legacy_mqtt_status_reads = 0
        self.legacy_mqtt_enabled_sets: list[bool] = []
        self.legacy_mqtt_enabled = True
        self.legacy_mqtt_status_error = False

    async def async_smartphone_forwarding_status(self) -> dict[str, Any]:
        self.active_smartphone_reads += 1
        return {"mode": 2, "state": "blocked"}

    async def async_ringer_status(self) -> dict[str, Any]:
        self.ringer_reads += 1
        if self.ringer_status_error:
            raise C300XAgentApiConnectionError("offline")
        return {"muted": False}

    async def async_set_ringer_muted(self, muted: bool) -> dict[str, Any]:
        self.ringer_sets.append(muted)
        return {"muted": muted}

    async def async_answering_machine_status(self) -> dict[str, Any]:
        self.answering_machine_reads += 1
        if self.answering_machine_status_error:
            raise C300XAgentApiConnectionError("offline")
        return {"enabled": True, "greeting_message_enabled": False}

    async def async_set_answering_machine_enabled(self, enabled: bool) -> dict[str, Any]:
        self.answering_machine_sets.append(enabled)
        return {"enabled": enabled, "greeting_message_enabled": False}

    async def async_ssh_status(self) -> dict[str, Any]:
        self.ssh_reads += 1
        if self.ssh_status_error:
            raise C300XAgentApiConnectionError("offline")
        return dict(self.ssh_status)

    async def async_set_ssh_enabled(self, enabled: bool) -> dict[str, Any]:
        self.ssh_sets.append(enabled)
        if self.ssh_set_error is not None:
            raise self.ssh_set_error
        return {"running": enabled}

    async def async_qml_patch_status(self) -> dict[str, Any]:
        self.qml_patch_status_reads += 1
        if self.qml_patch_status_error:
            raise C300XAgentApiConnectionError("offline")
        if self.qml_patch_actions[-1:] == ["apply"]:
            return {"available": True, "patched": True, "state": "patched"}
        if self.qml_patch_actions[-1:] == ["restore"]:
            return {"available": True, "patched": False, "state": "original"}
        return {"available": True, "patched": False, "state": "original"}

    async def async_apply_qml_patch(
        self,
        *,
        dynamic_homepage: bool = False,
    ) -> dict[str, Any]:
        _ = dynamic_homepage
        self.qml_patch_actions.append("apply")
        return {"available": True, "patched": True, "state": "patched"}

    async def async_restore_qml_patch(self) -> dict[str, Any]:
        self.qml_patch_actions.append("restore")
        return {"available": True, "patched": False, "state": "original"}

    async def async_firewall_status(self) -> dict[str, Any]:
        self.firewall_status_reads += 1
        if not self.maintenance_config_enabled:
            raise C300XAgentApiConnectionError("device agent returned HTTP 403")
        if not self.firewall_supported:
            raise C300XAgentApiUnsupportedError("firewall disabled")
        if self.firewall_actions[-1:] == ["apply"]:
            patched = True
            state = "patched"
        else:
            patched = False
            state = "original"
        return {
            "available": True,
            "family": "ipv4",
            "patched": patched,
            "state": state,
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
        }

    async def async_apply_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("apply")
        return {
            "available": True,
            "family": "ipv4",
            "patched": True,
            "state": "patched",
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
            "changed_files": 1,
        }

    async def async_restore_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("restore")
        return {
            "available": True,
            "family": "ipv4",
            "patched": False,
            "state": "original",
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
            "changed_files": 1,
        }

    async def async_ipv6_firewall_status(self) -> dict[str, Any]:
        self.ipv6_firewall_status_reads += 1
        if not self.maintenance_config_enabled:
            raise C300XAgentApiConnectionError("device agent returned HTTP 403")
        if not self.ipv6_firewall_supported:
            raise C300XAgentApiUnsupportedError("ipv6 firewall disabled")
        if self.ipv6_firewall_actions[-1:] == ["apply"]:
            patched = True
            state = "patched"
        else:
            patched = False
            state = "original"
        return {
            "available": True,
            "family": "ipv6",
            "patched": patched,
            "state": state,
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
        }

    async def async_apply_ipv6_firewall(self) -> dict[str, Any]:
        self.ipv6_firewall_actions.append("apply")
        return {
            "available": True,
            "family": "ipv6",
            "patched": True,
            "state": "patched",
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
            "changed_files": 1,
        }

    async def async_restore_ipv6_firewall(self) -> dict[str, Any]:
        self.ipv6_firewall_actions.append("restore")
        return {
            "available": True,
            "family": "ipv6",
            "patched": False,
            "state": "original",
            "exists": True,
            "backup_available": True,
            "api_port": 8091,
            "changed_files": 1,
        }

    async def async_auth_config_status(self) -> dict[str, Any]:
        self.auth_config_reads += 1
        if self.auth_config_error:
            raise C300XAgentApiConnectionError("offline")
        return {
            "no_auth": True,
            "api_token_configured": False,
            "maintenance_token_configured": True,
            "maintenance_enabled": self.maintenance_config_enabled,
            "maintenance_no_auth_allowed": False,
            "mdns_enabled": True,
            "firewall_enabled": self.firewall_config_enabled,
            "ipv6_firewall_enabled": self.ipv6_firewall_config_enabled,
        }

    async def async_device_user_status(self) -> dict[str, Any]:
        self.device_user_status_reads += 1
        if self.device_user_status_error:
            raise C300XAgentApiConnectionError("offline")
        return {
            "homeassistant_user_present": True,
            "routes_consistent": True,
            "device_routing_applied": True,
            "media_user_label_applied": True,
        }

    async def async_ensure_homeassistant_user(
        self,
        *,
        account_label: str | None = None,
    ) -> dict[str, Any]:
        self.device_user_actions.append(f"ensure:{account_label or ''}")
        return {
            "homeassistant_user_present": True,
            "routes_consistent": True,
            "media_identity_available": True,
            "device_routing_applied": True,
            "device_routing_state": "patched",
            "device_routing_backup_present": True,
            "media_user_label_applied": True,
            "media_user_label_state": "patched",
            "account_label": account_label,
        }

    async def async_restore_homeassistant_media_user_setup(self) -> dict[str, Any]:
        self.device_user_actions.append("restore")
        return {
            "homeassistant_user_present": False,
            "routes_consistent": False,
            "media_identity_available": False,
            "device_routing_applied": False,
            "device_routing_state": "original",
            "media_user_label_applied": False,
            "media_user_label_state": "original",
        }

    async def async_set_no_auth_enabled(
        self,
        enabled: bool,
        *,
        api_token: str | None = None,
        maintenance_token: str | None = None,
        maintenance_no_auth_allowed: bool | None = None,
    ) -> dict[str, Any]:
        self.no_auth_sets.append(
            (enabled, api_token, maintenance_token, maintenance_no_auth_allowed)
        )
        return {
            "no_auth": enabled,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_no_auth_allowed": bool(maintenance_no_auth_allowed),
            "mdns_enabled": True,
        }

    async def async_set_mdns_enabled(self, enabled: bool) -> dict[str, Any]:
        self.mdns_sets.append(enabled)
        return {
            "no_auth": True,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_no_auth_allowed": False,
            "mdns_enabled": enabled,
        }

    async def async_set_maintenance_no_auth_allowed(
        self,
        enabled: bool,
    ) -> dict[str, Any]:
        self.maintenance_no_auth_sets.append(enabled)
        return {
            "no_auth": True,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_no_auth_allowed": enabled,
            "mdns_enabled": True,
        }

    async def async_set_firewall_enabled(self, enabled: bool) -> dict[str, Any]:
        self.firewall_enable_sets.append(enabled)
        self.firewall_config_enabled = enabled
        if enabled:
            self.firewall_supported = True
            self.maintenance_config_enabled = True
        return {
            "no_auth": True,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_enabled": self.maintenance_config_enabled,
            "maintenance_no_auth_allowed": False,
            "mdns_enabled": True,
            "firewall_enabled": enabled,
        }

    async def async_set_ipv6_firewall_enabled(self, enabled: bool) -> dict[str, Any]:
        self.ipv6_firewall_enable_sets.append(enabled)
        self.ipv6_firewall_config_enabled = enabled
        if enabled:
            self.ipv6_firewall_supported = True
            self.maintenance_config_enabled = True
        return {
            "no_auth": True,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_enabled": self.maintenance_config_enabled,
            "maintenance_no_auth_allowed": False,
            "mdns_enabled": True,
            "ipv6_firewall_enabled": enabled,
        }

    async def async_mqtt_status(self) -> dict[str, Any]:
        self.mqtt_status_reads += 1
        if self.mqtt_status_error:
            raise C300XAgentApiConnectionError("offline")
        return {
            "available": True,
            "enabled": self.mqtt_enabled,
            "configured": True,
            "connected": self.mqtt_enabled,
            "subscribed": self.mqtt_enabled,
            "host_configured": True,
            "username_configured": True,
            "password_configured": True,
            "port": 1883,
            "client_id": "c300x-native-agent",
            "command_host": "127.0.0.1",
            "command_port": 30006,
            "command_topic": "Bticino/rx",
            "event_topic": "Bticino/tx",
            "json_event_topic": None,
            "status_topic": "Bticino/start_date",
            "availability_topic": "Bticino/LastWillT",
            "qos": 0,
            "keepalive_seconds": 120,
        }

    async def async_set_mqtt_enabled(self, enabled: bool) -> dict[str, Any]:
        self.mqtt_enabled_sets.append(enabled)
        self.mqtt_enabled = enabled
        if enabled:
            self.legacy_mqtt_enabled = False
        return await self.async_mqtt_status()

    async def async_legacy_mqtt_status(self) -> dict[str, Any]:
        self.legacy_mqtt_status_reads += 1
        if self.legacy_mqtt_status_error:
            raise C300XAgentApiConnectionError("offline")
        return {
            "available": True,
            "enabled": self.legacy_mqtt_enabled,
            "installed": self.legacy_mqtt_enabled,
            "running": self.legacy_mqtt_enabled,
            "backup_available": True,
            "native_enabled": self.mqtt_enabled,
            "exclusive": True,
            "script_path": "/etc/tcpdump2mqtt/TcpDump2Mqtt.sh",
            "bridge_blocked": not self.legacy_mqtt_enabled,
            "watchdog": True,
            "init_link": "/etc/rc5.d/S99TcpDump2Mqtt",
            "flexisip_backup_available": True,
            "flexisip_restart_marker": True,
            "flexisip_reference_state": "legacy_mqtt_patch",
        }

    async def async_set_legacy_mqtt_enabled(self, enabled: bool) -> dict[str, Any]:
        self.legacy_mqtt_enabled_sets.append(enabled)
        self.legacy_mqtt_enabled = enabled
        if enabled:
            self.mqtt_enabled = False
        return await self.async_legacy_mqtt_status()


@dataclass
class _FakeConnectionState:
    available: bool = True


@dataclass
class _FakeRuntimeData:
    capabilities: dict[str, Any] = field(default_factory=dict)
    api: _FakeApi = field(default_factory=_FakeApi)
    connection_state: _FakeConnectionState = field(default_factory=_FakeConnectionState)
    qml_patch_status: dict[str, Any] = field(default_factory=dict)
    qml_patch_status_updated_at: Any = None
    device_user_status: dict[str, Any] = field(default_factory=dict)
    ssh_status: dict[str, Any] = field(default_factory=dict)


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    runtime_data: _FakeRuntimeData = field(default_factory=_FakeRuntimeData)

    def __post_init__(self) -> None:
        # A set-up 3.1 entry: the config flow stored the station id.
        self.data.setdefault("station_id", "c300x-0123456789ab")

    def async_on_unload(self, func: Any) -> None:
        pass


def _add_to_hass(*entities: Any) -> None:
    """What Home Assistant does with an enabled entity, and never with a disabled one."""

    async def add() -> None:
        for entity in entities:
            entity.hass = SimpleNamespace(bus=SimpleNamespace(async_listen=lambda *_: lambda: None))
            await entity.async_added_to_hass()

    asyncio.run(add())


_ALL_CAPABILITIES: dict[str, Any] = {
    "ringer": {"supported": True, "mute": True},
    "answering_machine": {"supported": True},
    "device_user": {"supported": True},
    "doorbell_video": {"supported": True},
    "touch_tone": {"supported": True},
    "wifi": {"supported": True},
    "auth": {"supported": True, "configurable": True},
    "ipv6_firewall_hook": True,
    "maintenance": {
        "supported": True,
        **dict.fromkeys(
            (
                "ssh_start", "qml_status", "qml_patch", "qml_restore", "firewall_status",
                "firewall_apply", "firewall_restore", "ipv6_firewall_status",
                "ipv6_firewall_apply", "ipv6_firewall_restore", "mqtt_status", "mqtt_config",
                "legacy_mqtt_status", "legacy_mqtt_config",
            ),
            True,
        ),
    },
}


def test_setup_asks_the_station_only_for_the_switches_in_use(monkeypatch) -> None:
    """A disabled switch is never added to Home Assistant and costs no request."""

    import custom_components.bticino_c300x.switch_save_images as save_images

    monkeypatch.setattr(save_images, "async_track_outdoor_units", lambda *args: None)
    monkeypatch.setattr(save_images, "async_dispatcher_connect", lambda *args: None)
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(capabilities=dict(_ALL_CAPABILITIES)),
        options={"video_enabled": True},
    )
    api = entry.runtime_data.api
    requests: list[str] = []

    def counted(name: str, call: Any) -> Any:
        def request(*args: Any, **kwargs: Any) -> Any:
            requests.append(name)
            return call(*args, **kwargs)
        return request

    for name in dir(api):
        if name.startswith("async_") and name.endswith("_status"):
            setattr(api, name, counted(name, getattr(api, name)))
    api.async_touch_tone_status = lambda: _async_value(requests, "async_touch_tone_status", {"enabled": True, "available": True})
    api.async_wifi_status = lambda: _async_value(requests, "async_wifi_status", {"power_save_setting": True})
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    disabled = [entity for entity in entities if not entity.entity_registry_enabled_default]
    assert len(disabled) == 9
    # The platform itself asks nothing. Before, it read every switch: 12 requests,
    # and the touch tone a second time when it was added.
    assert requests == []

    _add_to_hass(*(entity for entity in entities if entity.entity_registry_enabled_default))

    assert sorted(requests) == [
        "async_answering_machine_status",
        "async_qml_patch_status",
        "async_ringer_status",
        "async_touch_tone_status",
        "async_wifi_status",
    ]
    assert {type(entity).__name__ for entity in entities} >= {"C300XTouchToneSwitch", "C300XWifiPowerSaveSwitch"}


def test_ringer_mute_and_volume_start_from_one_answer() -> None:
    from custom_components.bticino_c300x import number
    from custom_components.bticino_c300x.setup_reads import SetupReads

    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={"ringer": {"supported": True, "volume": True}}))
    entry.runtime_data.setup_reads = SetupReads()  # type: ignore[attr-defined]
    api = entry.runtime_data.api
    api.async_ringer_status = lambda: _async_value(api, "ringer", {"muted": True, "volume": 4})  # type: ignore[method-assign]
    api.requests = []  # type: ignore[attr-defined]

    async def run() -> None:
        numbers: list[Any] = []
        await number.async_setup_entry(None, entry, numbers.extend)  # type: ignore[arg-type]
        mute = C300XRingerMuteSwitch(entry)  # type: ignore[arg-type]
        mute.hass = SimpleNamespace(bus=SimpleNamespace(async_listen=lambda *_: lambda: None))
        await mute.async_added_to_hass()
        assert (numbers[0].native_value, mute.is_on) == (4, True)
        # Before: one request of the number platform and one of the switch.
        assert api.requests == ["ringer"]  # type: ignore[attr-defined]
        # A later refresh asks the station, also while the setup still runs.
        await mute.async_update()
        await numbers[0].async_update()
        assert api.requests == ["ringer"] * 3  # type: ignore[attr-defined]

    asyncio.run(run())


def test_display_patch_switch_starts_from_the_status_the_setup_read() -> None:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=dict(_ALL_CAPABILITIES)))
    api = entry.runtime_data.api
    # The setup read the status before the platforms and stored it.
    entry.runtime_data.qml_patch_status = {"available": True, "patched": True, "state": "patched"}
    entry.runtime_data.qml_patch_status_updated_at = "2026-12-02T10:00:00Z"
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]

    _add_to_hass(entity)

    assert api.qml_patch_status_reads == 0
    assert entity.available and entity.is_on is True

    # Without that status (its read failed) the switch asks the station.
    entry.runtime_data.qml_patch_status = {}
    entry.runtime_data.qml_patch_status_updated_at = None
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]
    _add_to_hass(entity)
    assert api.qml_patch_status_reads == 1


async def _async_value(requests: Any, name: str, value: Any) -> Any:
    getattr(requests, "requests", requests).append(name)
    return value


def test_setup_entry_adds_capability_backed_switches(monkeypatch) -> None:
    import custom_components.bticino_c300x.switch_save_images as save_images

    # The unit switches follow the station's units; covered with the switches themselves.
    monkeypatch.setattr(save_images, "async_track_outdoor_units", lambda *args: None)
    monkeypatch.setattr(save_images, "async_dispatcher_connect", lambda *args: None)
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "ringer": {"supported": True, "mute": True},
                "answering_machine": {"supported": True},
                "device_user": {"supported": True},
                "doorbell_video": {"supported": True},
            }
        ),
        options={"video_enabled": True},
    )
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    assert any(isinstance(entity, C300XRingerMuteSwitch) for entity in entities)
    assert any(isinstance(entity, C300XAnsweringMachineSwitch) for entity in entities)
    assert any(
        isinstance(entity, C300XHomeAssistantMediaUserSetupSwitch)
        for entity in entities
    )


def test_ringer_unmuted_event_updates_switch_state() -> None:
    entity = C300XRingerMuteSwitch(_FakeEntry())  # type: ignore[arg-type]

    entity._handle_agent_event(
        SimpleNamespace(data={"entry_id": "entry-1", "event_type": "ringer_unmuted"})
    )

    assert entity.is_on is False


def test_ringer_mute_exclusion_does_not_disable_volume_or_events() -> None:
    from custom_components.bticino_c300x.capabilities import events_for_capabilities
    from custom_components.bticino_c300x.number import _supports_ringer_volume

    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={
        "ringer": {"supported": True, "mute": False, "volume": True},
    }))
    entities = []
    asyncio.run(async_setup_entry(None, entry, entities.extend))
    assert not any(isinstance(entity, C300XRingerMuteSwitch) for entity in entities)
    assert _supports_ringer_volume(entry)
    assert "ringer.muted" in events_for_capabilities(entry.runtime_data.capabilities)
    assert entry.runtime_data.api.ringer_reads == 0


def test_ringer_switch_refreshes_and_updates_mute_state() -> None:
    entry = _FakeEntry()
    entity = C300XRingerMuteSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.ringer_reads == 1
    assert entry.runtime_data.api.ringer_sets == [True, False]
    assert entity.is_on is False
    assert entity.available is True


def test_ringer_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry()
    entry.runtime_data.api.ringer_status_error = True
    entity = C300XRingerMuteSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is None


@pytest.mark.parametrize("muted", [True, False])
def test_ringer_write_failure_is_a_handled_ha_error_without_retry(muted: bool) -> None:
    entry = _FakeEntry()
    entity = C300XRingerMuteSwitch(entry)  # type: ignore[arg-type]
    entity._muted = not muted
    calls: list[bool] = []

    async def reject(value: bool) -> dict[str, Any]:
        calls.append(value)
        raise C300XAgentApiConnectionError("device agent returned HTTP 409: ringer_not_applied")

    entry.runtime_data.api.async_set_ringer_muted = reject  # type: ignore[method-assign]
    action = entity.async_turn_on if muted else entity.async_turn_off
    with pytest.raises(HomeAssistantError, match="ringer_not_applied"):
        asyncio.run(action())
    assert calls == [muted]
    assert entity.is_on is not muted
    assert entry.runtime_data.api.ringer_reads == 0


def test_ringer_event_ignores_foreign_or_unrelated_updates() -> None:
    entity = C300XRingerMuteSwitch(_FakeEntry())  # type: ignore[arg-type]
    entity._muted = True

    entity._handle_agent_event(
        SimpleNamespace(data={"entry_id": "other", "event_type": "ringer_unmuted"})
    )
    entity._handle_agent_event(
        SimpleNamespace(data={"entry_id": "entry-1", "event_type": "doorbell_pressed"})
    )

    assert entity.is_on is True


def test_answering_machine_switch_refreshes_and_updates_state() -> None:
    entry = _FakeEntry()
    entity = C300XAnsweringMachineSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_off())
    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.answering_machine_reads == 1
    assert entry.runtime_data.api.answering_machine_sets == [False, True]
    assert entity.is_on is True
    assert entity.extra_state_attributes == {"greeting_message_enabled": False}
    assert entity.available is True


def test_answering_machine_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry()
    entry.runtime_data.api.answering_machine_status_error = True
    entity = C300XAnsweringMachineSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is None


def test_maintenance_ssh_switch_refreshes_running_state() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "ssh_start": True}},
        )
    )
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.ssh_reads == 1
    assert entity.is_on is True


def test_maintenance_ssh_switch_stops_ssh() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "ssh_start": True}},
        )
    )
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.ssh_sets == [False]
    assert entity.is_on is False


def test_maintenance_ssh_switch_starts_ssh() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "ssh_start": True}},
        )
    )
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.ssh_sets == [True]
    assert entity.is_on is True


MANAGED_SSH = {"running": True, "enabled": True, "state": "managed_externally",
               "manager": "c300x-ssh", "listening": True, "factory_running": False}


def _ssh_entry(status: dict[str, Any]) -> _FakeEntry:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "ssh_start": True}},
        )
    )
    entry.runtime_data.api.ssh_status = status
    return entry


@pytest.mark.parametrize("turn", ["async_turn_on", "async_turn_off"])
def test_maintenance_ssh_switch_shows_ssh_kept_by_another_tool_and_refuses_changes(
    turn: str,
) -> None:
    entry = _ssh_entry(dict(MANAGED_SSH))
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.is_on is True
    assert entity.available is True
    assert entity.extra_state_attributes == {
        "ssh_state": "managed_externally", "managed_by": "c300x-ssh",
    }
    assert entry.runtime_data.ssh_status["state"] == "managed_externally"
    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(getattr(entity, turn)())
    assert raised.value.translation_key == "ssh_managed_externally"
    assert raised.value.translation_placeholders["manager"] == "c300x-ssh"
    # Read again before refusing, never sent to the station.
    assert entry.runtime_data.api.ssh_reads == 2
    assert entry.runtime_data.api.ssh_sets == []
    assert entity.is_on is True


def test_maintenance_ssh_switch_toggles_again_once_the_other_tool_is_gone() -> None:
    entry = _ssh_entry(dict(MANAGED_SSH))
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]
    asyncio.run(entity.async_update())
    entry.runtime_data.api.ssh_status = {"running": True, "state": "running", "manager": None}

    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.ssh_sets == [False]
    assert entity.is_on is False


def test_maintenance_ssh_switch_reports_the_agents_refusal() -> None:
    entry = _ssh_entry({"running": False, "state": "stopped", "manager": None})
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]
    asyncio.run(entity.async_update())
    # Another tool started its dropbear since the last read.
    entry.runtime_data.api.ssh_status = {**MANAGED_SSH, "manager": "c100x-ssh"}
    entry.runtime_data.api.ssh_set_error = C300XAgentApiConnectionError(
        "409", http_status=409, agent_state="ssh_managed_externally")

    with pytest.raises(HomeAssistantError) as raised:
        asyncio.run(entity.async_turn_on())

    assert raised.value.translation_key == "ssh_managed_externally"
    assert raised.value.translation_placeholders["manager"] == "c100x-ssh"
    assert entity.is_on is True


def test_maintenance_ssh_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "ssh_start": True}},
        )
    )
    entry.runtime_data.api.ssh_status_error = True
    entity = C300XMaintenanceSshSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_homeassistant_media_user_setup_refreshes_before_hass_is_bound() -> None:
    entry = _FakeEntry()
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.device_user_status_reads == 1
    assert entry.runtime_data.device_user_status["homeassistant_user_present"] is True
    assert entity.available is True
    assert entity.is_on is True


def test_homeassistant_media_user_setup_applies_and_restores_with_hass_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _FakeEntry()
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]
    entity.hass = SimpleNamespace(
        config=SimpleNamespace(location_name="Test"),
        config_entries=SimpleNamespace(async_update_entry=lambda target, *, options: setattr(target, "options", options)),
    )
    repair_calls: list[str] = []
    repair_issues = types.ModuleType("custom_components.bticino_c300x.repair_issues")
    repair_issues.async_sync_entry_repair_issues = (
        lambda hass, entry: repair_calls.append("repair")
    )

    monkeypatch.setitem(
        sys.modules,
        "custom_components.bticino_c300x.repair_issues",
        repair_issues,
    )

    async def refresh_diagnostics(hass: object, entry: object) -> None:
        repair_calls.append("diagnostics")

    monkeypatch.setattr(
        "custom_components.bticino_c300x.switch.async_refresh_agent_diagnostics",
        refresh_diagnostics,
    )

    asyncio.run(entity.async_turn_on())
    assert entry.runtime_data.api.device_user_actions == [
        "ensure:Home Assistant Test"
    ]
    assert entity.is_on is True
    assert entity.extra_state_attributes["media_identity_available"] is True
    assert entry.options["create_homeassistant_user"] is True

    asyncio.run(entity.async_turn_off())
    assert entry.runtime_data.api.device_user_actions == [
        "ensure:Home Assistant Test",
        "restore",
    ]
    assert entity.is_on is False
    assert entity.extra_state_attributes["media_identity_available"] is False
    assert entry.options["create_homeassistant_user"] is False
    assert repair_calls == ["repair", "diagnostics", "repair", "diagnostics"]


def test_homeassistant_media_user_setup_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry()
    entry.runtime_data.api.device_user_status_error = True
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is None


def test_homeassistant_media_user_setup_translates_agent_errors() -> None:
    entry = _FakeEntry()
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]
    entity.hass = SimpleNamespace(config=SimpleNamespace(location_name="Test"))

    async def unsupported_ensure(*, account_label: str | None = None) -> dict[str, Any]:
        _ = account_label
        raise C300XAgentApiUnsupportedError("unsupported")

    async def failed_restore() -> dict[str, Any]:
        raise C300XAgentApiConnectionError("offline")

    entry.runtime_data.api.async_ensure_homeassistant_user = unsupported_ensure  # type: ignore[method-assign]
    with pytest.raises(Exception, match="does not support device-user setup"):
        asyncio.run(entity.async_turn_on())

    entry.runtime_data.api.async_restore_homeassistant_media_user_setup = failed_restore  # type: ignore[method-assign]
    with pytest.raises(Exception, match="media user restore failed"):
        asyncio.run(entity.async_turn_off())


def test_gui_function_patch_switch_uses_read_only_status() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_status": True,
                    "qml_patch": True,
                    "qml_restore": True,
                }
            },
        )
    )
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.qml_patch_status_reads == 1
    assert entry.runtime_data.api.qml_patch_actions == []
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "original"


@pytest.mark.parametrize("overlay", ["failed", "incomplete", "off"])
def test_gui_function_patch_switch_exposes_unconfirmed_activation_without_saving_success(overlay):
    entry = _FakeEntry()
    status = {"patched": True, "core_patched": True, "gui_running": True, "qt5_overlay": overlay}
    entry.runtime_data.qml_patch_status = status
    entity = C300XGuiFunctionPatchSwitch(entry)
    assert entity.is_on is None
    assert entity.extra_state_attributes["qt5_overlay"] == overlay
    # No hass is attached: a false success would try to save the options here.
    entity._follow_with_setting(status, True)


def test_gui_function_patch_switch_applies_and_restores_patch() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_status": True,
                    "qml_patch": True,
                    "qml_restore": True,
                }
            },
        )
    )
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]
    saved: list[dict[str, Any]] = []

    def update_entry(updated: Any, *, options: dict[str, Any]) -> None:
        saved.append(options)
        updated.options = options

    entity.hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update_entry))

    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.qml_patch_actions == ["apply", "restore"]
    assert entry.runtime_data.qml_patch_status["state"] == "original"
    assert entity.is_on is False
    # The Display setting follows the switch, so saving the settings keeps it.
    assert [options["device_ui_enabled"] for options in saved] == [True, False]
    # A setting that already matches is not saved again.
    asyncio.run(entity.async_turn_off())
    assert len(saved) == 2


def test_gui_function_patch_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_status": True,
                    "qml_patch": True,
                    "qml_restore": True,
                }
            },
        )
    )
    entry.runtime_data.api.qml_patch_status_error = True
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_gui_function_patch_dispatch_is_noop_without_hass() -> None:
    entity = C300XGuiFunctionPatchSwitch(_FakeEntry())  # type: ignore[arg-type]

    entity._dispatch_qml_patch_changed()

    assert not getattr(entity, "wrote_state", False)


def test_gui_function_patch_dispatch_sends_entry_signal_when_hass_is_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, str, str]] = []
    monkeypatch.setattr(
        "custom_components.bticino_c300x.switch.async_dispatcher_send",
        lambda hass, signal, entry_id: calls.append((hass, signal, entry_id)),
    )
    entity = C300XGuiFunctionPatchSwitch(_FakeEntry())  # type: ignore[arg-type]
    entity.hass = SimpleNamespace()

    entity._dispatch_qml_patch_changed()

    assert calls == [(entity.hass, "bticino_c300x_qml_patch_changed", "entry-1")]


def test_gui_function_patch_push_updates_matching_entry_only() -> None:
    entry = _FakeEntry()
    entity = C300XGuiFunctionPatchSwitch(entry)  # type: ignore[arg-type]

    entity._handle_qml_patch_changed("other")
    assert entity.is_on is None

    entry.runtime_data.qml_patch_status = {"available": True, "patched": True}
    entity._handle_qml_patch_changed("entry-1")

    assert entity.is_on is True
    assert getattr(entity, "wrote_state", False) is True


def test_firewall_patch_switch_uses_read_only_status() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "firewall_status": True,
                    "firewall_apply": True,
                    "firewall_restore": True,
                }
            },
        )
    )
    entity = _firewall_switch(entry)

    assert entity.entity_registry_enabled_default is False
    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.firewall_status_reads == 1
    assert entry.runtime_data.api.firewall_actions == []
    assert entity.is_on is False
    assert entity.extra_state_attributes["family"] == "ipv4"


def test_firewall_patch_switch_applies_and_restores_patch() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "firewall_status": True,
                    "firewall_apply": True,
                    "firewall_restore": True,
                }
            },
        )
    )
    entity = _firewall_switch(entry)

    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.firewall_actions == ["apply", "restore"]
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "original"


def test_firewall_patch_switch_exists_before_endpoint_is_enabled() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.firewall_supported = False
    entry.runtime_data.api.firewall_config_enabled = False
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    entity = next(item for item in entities if _is_switch(item, "firewall_patch"))
    assert entity.is_on is None
    _add_to_hass(entity)
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "disabled"

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.firewall_enable_sets == [True]
    assert entry.runtime_data.api.firewall_actions == ["apply"]
    assert entity.is_on is True


def test_firewall_patch_switch_recovers_when_maintenance_is_disabled() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.maintenance_config_enabled = False
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    entity = next(item for item in entities if _is_switch(item, "firewall_patch"))
    _add_to_hass(entity)
    assert entity.available is True
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "disabled"

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.firewall_enable_sets == [True]
    assert entry.runtime_data.api.firewall_actions == ["apply"]
    assert entity.is_on is True


def test_firewall_patch_switch_marks_unavailable_when_endpoint_is_unsupported() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "firewall_status": True,
                    "firewall_apply": True,
                    "firewall_restore": True,
                }
            },
        )
    )
    entry.runtime_data.api.firewall_supported = False
    entity = _firewall_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_firewall_patch_switch_marks_unavailable_when_status_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "firewall_status": True,
                    "firewall_apply": True,
                    "firewall_restore": True,
                }
            },
        )
    )
    entry.runtime_data.api.maintenance_config_enabled = False
    entity = _firewall_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_firewall_disabled_check_is_false_when_auth_status_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    entity = _firewall_switch(entry)

    assert asyncio.run(entity._async_configured_endpoint_disabled()) is False


def test_ipv6_firewall_patch_switch_uses_read_only_status() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "ipv6_firewall_hook": True,
                "maintenance": {
                    "supported": True,
                    "ipv6_firewall_status": True,
                    "ipv6_firewall_apply": True,
                    "ipv6_firewall_restore": True,
                }
            },
        )
    )
    entity = _ipv6_firewall_switch(entry)

    assert entity.entity_registry_enabled_default is False
    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.ipv6_firewall_status_reads == 1
    assert entry.runtime_data.api.ipv6_firewall_actions == []
    assert entity.is_on is False
    assert entity.extra_state_attributes["family"] == "ipv6"


def test_ipv6_firewall_patch_switch_applies_and_restores_patch() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "ipv6_firewall_status": True,
                    "ipv6_firewall_apply": True,
                    "ipv6_firewall_restore": True,
                }
            },
        )
    )
    entity = _ipv6_firewall_switch(entry)

    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.ipv6_firewall_actions == ["apply", "restore"]
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "original"


def test_ipv6_firewall_patch_switch_exists_before_endpoint_is_enabled() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "auth": {"supported": True, "configurable": True},
                "ipv6_firewall_hook": True,
            },
        )
    )
    entry.runtime_data.api.ipv6_firewall_supported = False
    entry.runtime_data.api.ipv6_firewall_config_enabled = False
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    entity = next(
        item for item in entities if _is_switch(item, "ipv6_firewall_patch")
    )
    _add_to_hass(entity)
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "disabled"

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.ipv6_firewall_enable_sets == [True]
    assert entry.runtime_data.api.ipv6_firewall_actions == ["apply"]
    assert entity.is_on is True


@pytest.mark.parametrize("hook", [None, True, False])
def test_ipv6_firewall_patch_switch_only_where_the_station_has_the_hook(hook: bool | None) -> None:
    """Firmware 3.0.x has no IPv6 firewall start script: no switch to offer there."""

    capabilities: dict[str, Any] = {"auth": {"supported": True, "configurable": True}}
    if hook is not None:
        capabilities["ipv6_firewall_hook"] = hook
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=capabilities))
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    offered = [item for item in entities if _is_switch(item, "ipv6_firewall_patch")]
    assert len(offered) == (1 if hook is True else 0)
    assert any(_is_switch(item, "firewall_patch") for item in entities)


def test_ipv6_firewall_patch_switch_recovers_when_maintenance_is_disabled() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "auth": {"supported": True, "configurable": True},
                "ipv6_firewall_hook": True,
            },
        )
    )
    entry.runtime_data.api.maintenance_config_enabled = False
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    entity = next(
        item for item in entities if _is_switch(item, "ipv6_firewall_patch")
    )
    _add_to_hass(entity)
    assert entity.available is True
    assert entity.is_on is False
    assert entity.extra_state_attributes["state"] == "disabled"

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.ipv6_firewall_enable_sets == [True]
    assert entry.runtime_data.api.ipv6_firewall_actions == ["apply"]
    assert entity.is_on is True


def test_ipv6_firewall_patch_switch_marks_unavailable_when_endpoint_is_unsupported() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "ipv6_firewall_status": True,
                    "ipv6_firewall_apply": True,
                    "ipv6_firewall_restore": True,
                }
            },
        )
    )
    entry.runtime_data.api.ipv6_firewall_supported = False
    entity = _ipv6_firewall_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_ipv6_firewall_patch_switch_marks_unavailable_when_status_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "ipv6_firewall_status": True,
                    "ipv6_firewall_apply": True,
                    "ipv6_firewall_restore": True,
                }
            },
        )
    )
    entry.runtime_data.api.maintenance_config_enabled = False
    entity = _ipv6_firewall_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_ipv6_firewall_disabled_check_is_false_when_auth_status_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    entity = _ipv6_firewall_switch(entry)

    assert asyncio.run(entity._async_configured_endpoint_disabled()) is False


def test_native_mqtt_bridge_switch_uses_read_only_status_and_toggles() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "mqtt_status": True,
                    "mqtt_config": True,
                }
            },
        )
    )
    entity = _native_mqtt_switch(entry)

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_on())
    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.mqtt_status_reads == 3
    assert entry.runtime_data.api.mqtt_enabled_sets == [True, False]
    assert entity.is_on is False
    assert entity.extra_state_attributes["configured"] is True
    assert entity.extra_state_attributes["connected"] is False
    assert entity.extra_state_attributes["event_topic"] == "Bticino/tx"


def test_native_mqtt_bridge_switch_clears_stale_on_state_when_offline() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "mqtt_status": True,
                    "mqtt_config": True,
                }
            },
        )
    )
    entry.runtime_data.api.mqtt_enabled = True
    entity = _native_mqtt_switch(entry)

    asyncio.run(entity.async_update())
    assert entity.available is True
    assert entity.is_on is True

    entry.runtime_data.api.mqtt_status_error = True
    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is False
    assert entity.extra_state_attributes["connected"] is None


def test_legacy_mqtt_bridge_switch_disables_and_enables_autostart() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "legacy_mqtt_status": True,
                    "legacy_mqtt_config": True,
                }
            },
        )
    )
    entity = _legacy_mqtt_switch(entry)

    assert entity.entity_registry_enabled_default is False
    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_off())
    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.legacy_mqtt_status_reads == 3
    assert entry.runtime_data.api.legacy_mqtt_enabled_sets == [False, True]
    assert entity.is_on is True
    assert entity.extra_state_attributes["backup_available"] is True
    assert entity.extra_state_attributes["script_path"] == (
        "/etc/tcpdump2mqtt/TcpDump2Mqtt.sh"
    )
    assert entity.extra_state_attributes["flexisip_reference_state"] == (
        "legacy_mqtt_patch"
    )
    assert entity.extra_state_attributes["bridge_blocked"] is False
    assert entity.extra_state_attributes["watchdog"] is True


def test_legacy_mqtt_bridge_switch_is_off_when_native_bridge_is_exclusive() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "legacy_mqtt_status": True,
                    "legacy_mqtt_config": True,
                }
            },
        )
    )
    entry.runtime_data.api.mqtt_enabled = True
    entry.runtime_data.api.legacy_mqtt_enabled = True
    entity = _legacy_mqtt_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.is_on is False
    assert entity.extra_state_attributes["native_enabled"] is True
    assert entity.extra_state_attributes["running"] is True


def test_legacy_mqtt_bridge_switch_clears_stale_on_state_when_offline() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "legacy_mqtt_status": True,
                    "legacy_mqtt_config": True,
                }
            },
        )
    )
    entry.runtime_data.api.legacy_mqtt_enabled = True
    entity = _legacy_mqtt_switch(entry)

    asyncio.run(entity.async_update())
    assert entity.available is True
    assert entity.is_on is True

    entry.runtime_data.api.legacy_mqtt_status_error = True
    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is False
    assert entity.extra_state_attributes["running"] is None


def test_maintenance_switches_are_created_without_capabilities_but_do_not_refresh() -> None:
    entry = _FakeEntry()
    entities: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]

    maintenance_entities = {
        item.unique_id.split("_", 1)[1]: item
        for item in entities
        if isinstance(
            item,
            (
                C300XAuthConfigSwitch,
                C300XFirewallPatchSwitch,
                C300XGuiFunctionPatchSwitch,
                C300XMaintenanceSshSwitch,
                C300XMqttBridgeSwitch,
            ),
        )
    }
    assert set(maintenance_entities) == {
        "firewall_patch",
        "gui_function_patch",
        "ipv6_firewall_patch",
        "legacy_mqtt_bridge",
        "legacy_tcpdump2mqtt_bridge",
        "maintenance_mdns_discovery",
        "maintenance_no_auth",
        "maintenance_no_auth_access",
        "maintenance_ssh",
    }
    _add_to_hass(*maintenance_entities.values())
    assert all(not entity.available for entity in maintenance_entities.values())
    assert entry.runtime_data.api.auth_config_reads == 0
    assert entry.runtime_data.api.ssh_reads == 0
    assert entry.runtime_data.api.qml_patch_status_reads == 0
    assert entry.runtime_data.api.firewall_status_reads == 0
    assert entry.runtime_data.api.ipv6_firewall_status_reads == 0
    assert entry.runtime_data.api.mqtt_status_reads == 0
    assert entry.runtime_data.api.legacy_mqtt_status_reads == 0


def test_no_auth_switch_refreshes_bootstrap_state() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _no_auth_switch(entry)

    asyncio.run(entity.async_update())

    assert entry.runtime_data.api.auth_config_reads == 1
    assert entity.is_on is True
    assert entity.extra_state_attributes == {
        "api_token_configured": False,
        "maintenance_token_configured": True,
        "maintenance_no_auth_allowed": False,
    }


def test_no_auth_switch_disables_bootstrap_mode() -> None:
    entry = _FakeEntry(
        data={
            "agent_token": "configured-agent-token",
            "maintenance_token": "configured-maintenance-token",
        }
    )
    entity = _no_auth_switch(entry)

    asyncio.run(entity.async_turn_off())

    assert entry.runtime_data.api.no_auth_sets == [
        (False, "configured-agent-token", "configured-maintenance-token", False)
    ]
    assert entity.is_on is False
    assert entity.extra_state_attributes["maintenance_no_auth_allowed"] is False


def test_no_auth_switch_enables_bootstrap_mode_without_tokens() -> None:
    entry = _FakeEntry(
        data={
            "agent_token": "configured-agent-token",
            "maintenance_token": "configured-maintenance-token",
        }
    )
    entity = _no_auth_switch(entry)

    asyncio.run(entity.async_turn_on())

    assert entry.runtime_data.api.no_auth_sets == [(True, None, None, None)]
    assert entity.is_on is True


def test_no_auth_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    entity = _no_auth_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_mdns_discovery_switch_updates_bootstrap_config() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _mdns_switch(entry)

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_off())

    assert entity.is_on is False
    assert entity.entity_registry_enabled_default is False
    assert entry.runtime_data.api.auth_config_reads == 1
    assert entry.runtime_data.api.mdns_sets == [False]


def test_mdns_discovery_switch_enables_bootstrap_discovery() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _mdns_switch(entry)

    asyncio.run(entity.async_turn_on())

    assert entity.is_on is True
    assert entry.runtime_data.api.mdns_sets == [True]


def test_mdns_discovery_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    entity = _mdns_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_maintenance_no_auth_switch_updates_bootstrap_config() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _maintenance_no_auth_switch(entry)

    asyncio.run(entity.async_update())
    asyncio.run(entity.async_turn_on())

    assert entity.is_on is True
    assert entity.extra_state_attributes == {"no_auth": True}
    assert entry.runtime_data.api.auth_config_reads == 1
    assert entry.runtime_data.api.maintenance_no_auth_sets == [True]


def test_maintenance_no_auth_switch_disables_bootstrap_access() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _maintenance_no_auth_switch(entry)

    asyncio.run(entity.async_turn_off())

    assert entity.is_on is False
    assert entry.runtime_data.api.maintenance_no_auth_sets == [False]


def test_maintenance_no_auth_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    entity = _maintenance_no_auth_switch(entry)

    asyncio.run(entity.async_update())

    assert entity.available is False


def test_auth_config_switches_share_initial_refresh() -> None:
    from custom_components.bticino_c300x.setup_reads import SetupReads

    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.setup_reads = SetupReads()  # type: ignore[attr-defined]
    no_auth = _no_auth_switch(entry)
    maintenance_no_auth = _maintenance_no_auth_switch(entry)
    mdns = _mdns_switch(entry)

    _add_to_hass(no_auth, maintenance_no_auth, mdns)

    assert entry.runtime_data.api.auth_config_reads == 1
    assert no_auth.is_on is True
    assert maintenance_no_auth.is_on is False
    assert mdns.is_on is True


def test_auth_config_initial_refresh_marks_all_unavailable_on_error() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entry.runtime_data.api.auth_config_error = True
    no_auth = _no_auth_switch(entry)
    maintenance_no_auth = _maintenance_no_auth_switch(entry)
    mdns = _mdns_switch(entry)

    _add_to_hass(no_auth, maintenance_no_auth, mdns)

    assert no_auth.available is False
    assert maintenance_no_auth.available is False
    assert mdns.available is False


def test_auth_config_push_updates_matching_switch_only() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"auth": {"supported": True, "configurable": True}},
        )
    )
    entity = _mdns_switch(entry)

    entity._handle_auth_config_status(
        "other",
        {"mdns_enabled": False},
    )
    assert entity.is_on is None

    entity._handle_auth_config_status(
        "entry-1",
        {"mdns_enabled": False},
    )

    assert entity.is_on is False
    assert getattr(entity, "wrote_state", False) is True


def test_mqtt_push_updates_matching_native_and_legacy_switches() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "mqtt_status": True,
                    "mqtt_config": True,
                    "legacy_mqtt_status": True,
                    "legacy_mqtt_config": True,
                }
            },
        )
    )
    native = _native_mqtt_switch(entry)
    legacy = _legacy_mqtt_switch(entry)

    native._handle_mqtt_status("other", {"native_enabled": True})
    legacy._handle_mqtt_status("other", {"legacy_enabled": True})
    assert native.is_on is None
    assert legacy.is_on is None

    native._handle_mqtt_status("entry-1", {"native_enabled": True})
    legacy._handle_mqtt_status(
        "entry-1",
        {
            "legacy_enabled": True,
            "legacy_installed": True,
            "native_enabled": False,
            "exclusive": True,
        },
    )

    assert native.is_on is True
    assert legacy.is_on is True


@pytest.mark.parametrize(("display_patch_offered", "unsupported", "is_on"), [
    (True, None, False), (False, None, True), (True, "display_program_unknown", True),
])
def test_media_user_setup_needs_the_display_label_only_where_there_is_a_display_patch(
    display_patch_offered: bool, unsupported: str | None, is_on: bool
) -> None:
    """No label without a Display patch: an agent that offers none, or a display it does not know."""

    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            capabilities={"maintenance": {"supported": True, "qml_core_patch": display_patch_offered}},
            qml_patch_status={"qt5_overlay": "off", "qt5_unsupported": unsupported},
        )
    )
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]
    entity._status = {
        "homeassistant_user_present": True,
        "routes_consistent": True,
        "device_routing_applied": True,
        "media_user_label_available": False,
        "media_user_label_applied": False,
    }

    assert entity.is_on is is_on


def test_an_agent_without_the_display_patch_gets_no_display_patch_switch() -> None:
    def switches(maintenance: dict[str, Any]) -> list[Any]:
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={"maintenance": maintenance}))
        entities: list[Any] = []
        asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]
        return [entity for entity in entities if isinstance(entity, C300XGuiFunctionPatchSwitch)]

    # Firmware 3.0.x with its Qt 5 display says so; the switch would stay unavailable.
    assert switches({"supported": True, "qml_patch": False}) == []
    assert len(switches({"supported": True, "qml_patch": True})) == 1
    # An agent that has not answered yet keeps the switch.
    assert len(switches({})) == 1


def test_a_c100x_gets_no_answering_machine_switch() -> None:
    from c100x_answering_capabilities import C100X, C300X

    for capabilities, expected in ((C100X, False), (C300X, True)):
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=dict(capabilities)))
        entities: list[Any] = []
        asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]
        assert any(isinstance(entity, C300XAnsweringMachineSwitch) for entity in entities) is expected


@pytest.mark.parametrize("refusal", ["foreign_active_route", "unsupported_active_route"])
def test_homeassistant_media_user_setup_names_a_foreign_active_route(refusal: str) -> None:
    from custom_components.bticino_c300x.api import C300XAgentApi

    entry = _FakeEntry()
    entity = C300XHomeAssistantMediaUserSetupSwitch(entry)  # type: ignore[arg-type]
    entity.hass = SimpleNamespace(config=SimpleNamespace(location_name="Test"))

    async def refused_ensure(*, account_label: str | None = None) -> dict[str, Any]:
        _ = account_label
        C300XAgentApi(object(), "http://agent.local:8080", "token")._raise_for_agent_status(  # type: ignore[arg-type]
            500,
            '{"ok":false,"error":"device_user_update_failed","detail":"' + refusal + '"}',
            "/api/v1/maintenance/device-user/actions/ensure-homeassistant",
        )
        raise AssertionError("refusal not raised")

    entry.runtime_data.api.async_ensure_homeassistant_user = refused_ensure  # type: ignore[method-assign]
    with pytest.raises(Exception) as raised:
        asyncio.run(entity.async_turn_on())
    assert getattr(raised.value, "translation_key", None) == refusal


def test_described_switches_keep_their_identity() -> None:
    """Unique-id suffix, translation key, category and default of each described switch."""

    from homeassistant.const import EntityCategory

    from custom_components.bticino_c300x.entity import entry_entity_unique_id

    entry = _FakeEntry()
    built = [
        *(C300XAuthConfigSwitch(entry, description) for description in AUTH_SWITCHES.values()),  # type: ignore[arg-type]
        *(C300XFirewallPatchSwitch(entry, description) for description in FIREWALL_SWITCHES.values()),  # type: ignore[arg-type]
        *(C300XMqttBridgeSwitch(entry, description) for description in MQTT_SWITCHES.values()),  # type: ignore[arg-type]
    ]
    assert [(entity.unique_id, entity.translation_key) for entity in built] == [
        (entry_entity_unique_id(entry, key), translation_key)  # type: ignore[arg-type]
        for key, translation_key in (
            ("maintenance_no_auth", "maintenance_no_auth"),
            ("maintenance_no_auth_access", "maintenance_no_auth_access"),
            ("maintenance_mdns_discovery", "maintenance_mdns_discovery"),
            ("firewall_patch", "firewall_patch"),
            ("ipv6_firewall_patch", "ipv6_firewall_patch"),
            # The native bridge keeps the unique id it had before the split.
            ("legacy_mqtt_bridge", "native_mqtt_bridge"),
            ("legacy_tcpdump2mqtt_bridge", "legacy_mqtt_bridge"),
        )
    ]
    for entity in built:
        assert entity.entity_category is EntityCategory.CONFIG
        assert entity.entity_registry_enabled_default is False
        assert entity.should_poll is False
        assert entity.device_class is None and entity.icon is None
