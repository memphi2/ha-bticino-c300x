from __future__ import annotations

import asyncio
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
    C300XAnsweringMachineSwitch,
    C300XRingerMuteSwitch,
    async_setup_entry,
)
from custom_components.bticino_c300x.switch_save_images import C300XSnapshotSwitch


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
        self.ringer_reads = 0
        self.ringer_sets: list[bool] = []
        self.ringer_status_error = False
        self.answering_machine_reads = 0
        self.answering_machine_sets: list[bool] = []
        self.answering_machine_status_error = False
        self.ssh_reads = 0
        self.ssh_sets: list[bool] = []
        self.ssh_status: dict[str, Any] = {"running": True}
        self.qml_patch_actions: list[str] = []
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
        self.device_user_actions: list[str] = []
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
        return dict(self.ssh_status)

    async def async_set_ssh_enabled(self, enabled: bool) -> dict[str, Any]:
        self.ssh_sets.append(enabled)
        return {"running": enabled}

    async def async_qml_patch_status(self) -> dict[str, Any]:
        if self.qml_patch_actions[-1:] == ["apply"]:
            return {"available": True, "patched": True, "state": "patched"}
        return {"available": True, "patched": False, "state": "original"}

    async def async_apply_qml_patch(
        self,
        *,
        dynamic_homepage: bool = False,
        display_mode: str | None = None,
    ) -> dict[str, Any]:
        _ = dynamic_homepage, display_mode
        self.qml_patch_actions.append("apply")
        return {"available": True, "patched": True, "state": "patched"}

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
            "api_port": 8091,
            "changed_files": 1,
        }

    async def async_auth_config_status(self) -> dict[str, Any]:
        self.auth_config_reads += 1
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
        return {
            "homeassistant_user_present": True,
            "routes_consistent": True,
            "device_routing_applied": True,
            "media_user_label_applied": True,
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
            # Like the agent: the native status also tells the legacy bridge's state.
            "legacy_installed": self.legacy_mqtt_enabled,
            "legacy_enabled": self.legacy_mqtt_enabled,
            "legacy_running": self.legacy_mqtt_enabled,
            "exclusive": True,
        }

    async def async_set_mqtt_enabled(self, enabled: bool) -> dict[str, Any]:
        self.mqtt_enabled_sets.append(enabled)
        self.mqtt_enabled = enabled
        if enabled:
            self.legacy_mqtt_enabled = False
        return await self.async_mqtt_status()

    async def async_legacy_mqtt_status(self) -> dict[str, Any]:
        self.legacy_mqtt_status_reads += 1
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
    assert not disabled
    # The platform itself asks nothing. Before, it read every switch: 12 requests,
    # and the touch tone a second time when it was added.
    assert requests == []

    _add_to_hass(*(entity for entity in entities if entity.entity_registry_enabled_default))

    assert sorted(requests) == [
        "async_answering_machine_status",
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
    assert all(entity.translation_key != "homeassistant_media_user_setup" for entity in entities)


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


def test_answering_machine_refreshes_after_a_display_change() -> None:
    entry = _FakeEntry()
    entity = C300XAnsweringMachineSwitch(entry)  # type: ignore[arg-type]
    asyncio.run(entity.async_turn_off())
    assert entity.is_on is False
    assert entity.should_poll
    asyncio.run(entity.async_update())
    assert entity.is_on is True


def test_answering_machine_switch_marks_unavailable_when_refresh_fails() -> None:
    entry = _FakeEntry()
    entry.runtime_data.api.answering_machine_status_error = True
    entity = C300XAnsweringMachineSwitch(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert entity.is_on is None


def test_a_c100x_gets_no_answering_machine_switch() -> None:
    from c100x_answering_capabilities import C100X, C300X

    for capabilities, expected in ((C100X, False), (C300X, True)):
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=dict(capabilities)))
        entities: list[Any] = []
        asyncio.run(async_setup_entry(None, entry, entities.extend))  # type: ignore[arg-type]
        assert any(isinstance(entity, C300XAnsweringMachineSwitch) for entity in entities) is expected
