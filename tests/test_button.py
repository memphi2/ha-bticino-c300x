from __future__ import annotations

import asyncio
import types
from dataclasses import dataclass, field
from typing import Any

import pytest

from custom_components.bticino_c300x import button as button_module  # noqa: E402
from custom_components.bticino_c300x.api_errors import (  # noqa: E402
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
)
from custom_components.bticino_c300x.button import (
    MAINTENANCE_BUTTONS,
    C300XDeleteLatestTextMemoButton,  # noqa: E402
    C300XDeleteLatestVideoMessageButton,
    C300XDeleteLatestVoiceMemoButton,
    C300XDeviceActivationButton,
    C300XMaintenanceButton,
    C300XStairLightButton,
    C300XStopDoorbellVideoButton,
    _activation_icon,
    async_setup_entry,
)
from custom_components.bticino_c300x.capabilities import (
    answering_machine_message_delete_supported,
    maintenance_action_is_advertised,
    maintenance_action_is_supported,
    memo_delete_supported,
)  # noqa: E402
from custom_components.bticino_c300x.const import (  # noqa: E402
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_UI_ENABLED,
    CONF_MAINTENANCE_TOKEN,
    CONF_VIDEO_ENABLED,
    DEVICE_ACTIVATION_MODE_AUTO,
    DEVICE_ACTIVATION_MODE_MANUAL,
)
from custom_components.bticino_c300x.data import C300XRuntimeResources
from custom_components.bticino_c300x.qml_patch import (  # noqa: E402
    async_apply_qml_core_patch_and_confirm,
    async_apply_qml_patch_and_confirm,
    async_restore_qml_patch_and_confirm,
)

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

HOME_ASSISTANT_ERROR = button_module.HomeAssistantError


def _is_button(entity: Any, key: str) -> bool:
    """Whether the entity is the maintenance button with this unique-id suffix."""

    return isinstance(entity, C300XMaintenanceButton) and entity.entity_description.key == key


def test_maintenance_buttons_default_visibility() -> None:
    for key in ("reboot", "restart_agent", "reload_gui"):
        assert C300XMaintenanceButton(_FakeEntry(), MAINTENANCE_BUTTONS[key]).entity_registry_enabled_default is True
    assert C300XMaintenanceButton(_FakeEntry(), MAINTENANCE_BUTTONS["remove_agent"]).entity_registry_enabled_default is False


class _FakeHass:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.config = types.SimpleNamespace(config_dir="/tmp")
        self.bus = types.SimpleNamespace(async_listen=lambda *_args: lambda: None)

    def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
        return asyncio.create_task(coro)

    def verify_event_loop_thread(self, _what: str) -> None:
        return


class _FakeMemoApi:
    def __init__(
        self,
        refreshed_memos: dict[str, Any] | None = None,
        refreshed_video_messages: dict[str, Any] | None = None,
        qml_status: dict[str, Any] | None = None,
    ) -> None:
        self.delete_calls: list[str] = []
        self.video_delete_calls: list[str] = []
        self.qml_patch_actions: list[str] = []
        self.firewall_actions: list[str] = []
        self.activation_calls: list[str] = []
        self.remove_agent_calls = 0
        self.reboot_calls = 0
        self.restart_agent_calls = 0
        self.reload_gui_calls = 0
        self.stop_video_calls = 0
        self.doorbell_video_status: dict[str, Any] = {
            "media_owner": "agent",
            "window_available": True,
            "bridge": {
                "media_owner": "agent",
                "clients": 0,
                "media_active": True,
            },
        }
        self.doorbell_video_status_calls = 0
        self.memos_calls = 0
        self.video_messages_calls = 0
        self._refreshed_memos = refreshed_memos or {}
        self._refreshed_video_messages = refreshed_video_messages or {}
        self._qml_status = qml_status

    async def async_delete_memo(self, memo_id: str) -> dict[str, Any]:
        self.delete_calls.append(memo_id)
        return {"ok": True, "deleted": True, "id": memo_id}

    async def async_memos(self) -> dict[str, Any]:
        self.memos_calls += 1
        return self._refreshed_memos

    async def async_delete_answering_machine_message(
        self,
        message_id: str,
    ) -> dict[str, Any]:
        self.video_delete_calls.append(message_id)
        return {"ok": True, "deleted": True, "id": message_id}

    async def async_activations(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "supported": True,
            "items": [
                {
                    "id": "front_lock",
                    "name": "Front lock",
                    "type": "lock",
                    "address_mode": "manual",
                    "address": "20",
                    "source": "config",
                    "executable": True,
                    "unit": None,
                },
                {
                    "id": "unknown",
                    "name": "Unknown",
                    "type": "unknown",
                    "source": "config",
                    "executable": False,
                },
            ],
        }

    async def async_run_device_activation(
        self,
        activation_id: str,
    ) -> dict[str, Any]:
        self.activation_calls.append(activation_id)
        return {"ok": True, "id": activation_id}

    async def async_stop_doorbell_video(self) -> dict[str, Any]:
        self.stop_video_calls += 1
        return {"ok": True}

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        self.doorbell_video_status_calls += 1
        return self.doorbell_video_status

    async def async_answering_machine_messages(self) -> dict[str, Any]:
        self.video_messages_calls += 1
        return self._refreshed_video_messages

    async def async_apply_qml_patch(
        self,
        *,
        dynamic_homepage: bool = False,
    ) -> dict[str, Any]:
        _ = dynamic_homepage
        self.qml_patch_actions.append("apply")
        return {
            "available": True,
            "patched": True,
            "state": "patched",
            "core_patched": True,
            "core_state": "patched",
        }

    async def async_apply_qml_core_patch(self) -> dict[str, Any]:
        self.qml_patch_actions.append("core_apply")
        return {
            "available": True,
            "patched": False,
            "state": "original",
            "core_patched": True,
            "core_state": "patched",
        }

    async def async_restore_qml_patch(self) -> dict[str, Any]:
        self.qml_patch_actions.append("restore")
        return {
            "available": True,
            "patched": False,
            "state": "original",
            "core_patched": True,
            "core_state": "patched",
        }

    async def async_qml_patch_status(self) -> dict[str, Any]:
        if self._qml_status is not None:
            return self._qml_status
        if self.qml_patch_actions[-1:] == ["apply"]:
            return {
                "available": True,
                "patched": True,
                "state": "patched",
                "core_patched": True,
                "core_state": "patched",
            }
        if self.qml_patch_actions[-1:] == ["core_apply"]:
            return {
                "available": True,
                "patched": False,
                "state": "original",
                "core_patched": True,
                "core_state": "patched",
            }
        if self.qml_patch_actions[-1:] == ["restore"]:
            return {
                "available": True,
                "patched": False,
                "state": "original",
                "core_patched": True,
                "core_state": "patched",
            }
        return {
            "available": True,
            "patched": False,
            "state": "original",
            "core_patched": False,
            "core_state": "original",
        }

    async def async_reload_gui(self) -> dict[str, Any]:
        self.reload_gui_calls += 1
        return {"ok": True, "action": "reload_gui"}

    async def async_remove_agent(self) -> dict[str, Any]:
        self.remove_agent_calls += 1
        return {"ok": True, "action": "remove_agent", "scheduled": True}

    async def async_restart_agent(self) -> dict[str, Any]:
        self.restart_agent_calls += 1
        return {"ok": True, "action": "restart_agent", "scheduled": True}

    async def async_reboot(self) -> dict[str, Any]:
        self.reboot_calls += 1
        return {"ok": True, "action": "reboot", "scheduled": True}

    async def async_apply_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("apply")
        return {"available": True, "patched": True, "state": "patched"}

    async def async_restore_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("restore")
        return {"available": True, "patched": False, "state": "original"}

    async def async_apply_ipv6_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("apply_ipv6")
        return {
            "available": True,
            "family": "ipv6",
            "patched": True,
            "state": "patched",
        }

    async def async_restore_ipv6_firewall(self) -> dict[str, Any]:
        self.firewall_actions.append("restore_ipv6")
        return {
            "available": True,
            "family": "ipv6",
            "patched": False,
            "state": "original",
        }


class _FailingMemoApi(_FakeMemoApi):
    def __init__(self, method: str, error: Exception) -> None:
        super().__init__()
        self._method = method
        self._error = error

    def _maybe_raise(self, method: str) -> None:
        if self._method == method:
            raise self._error

    async def async_activations(self) -> dict[str, Any]:
        self._maybe_raise("activations")
        return await super().async_activations()

    async def async_run_device_activation(self, activation_id: str) -> dict[str, Any]:
        self._maybe_raise("run_device_activation")
        return await super().async_run_device_activation(activation_id)

    async def async_stop_doorbell_video(self) -> dict[str, Any]:
        self._maybe_raise("stop_doorbell_video")
        return await super().async_stop_doorbell_video()

    async def async_reboot(self) -> dict[str, Any]:
        self._maybe_raise("reboot")
        return await super().async_reboot()

    async def async_remove_agent(self) -> dict[str, Any]:
        self._maybe_raise("remove_agent")
        return await super().async_remove_agent()

    async def async_restart_agent(self) -> dict[str, Any]:
        self._maybe_raise("restart_agent")
        return await super().async_restart_agent()

    async def async_reload_gui(self) -> dict[str, Any]:
        self._maybe_raise("reload_gui")
        return await super().async_reload_gui()

    async def async_memos(self) -> dict[str, Any]:
        self._maybe_raise("memos")
        return await super().async_memos()

    async def async_answering_machine_messages(self) -> dict[str, Any]:
        self._maybe_raise("answering_machine_messages")
        return await super().async_answering_machine_messages()

    async def async_delete_memo(self, memo_id: str) -> dict[str, Any]:
        self._maybe_raise("delete_memo")
        return await super().async_delete_memo(memo_id)

    async def async_delete_answering_machine_message(
        self,
        message_id: str,
    ) -> dict[str, Any]:
        self._maybe_raise("delete_answering_machine_message")
        return await super().async_delete_answering_machine_message(message_id)


@dataclass
class _FakeConnectionState:
    available: bool = True


@dataclass
class _FakeRuntimeData:
    capabilities: dict[str, Any] = field(default_factory=dict)
    api: _FakeMemoApi | None = None
    connection_state: _FakeConnectionState = field(default_factory=_FakeConnectionState)
    resources: C300XRuntimeResources = field(default_factory=C300XRuntimeResources)
    answering_machine_messages: dict[str, Any] = field(default_factory=dict)
    answering_machine_messages_updated_at: Any = None

    memos: dict[str, Any] = field(default_factory=dict)
    memos_updated_at: Any = None

    qml_patch_status: dict[str, Any] = field(default_factory=dict)
    qml_patch_status_updated_at: Any = None
    device_user_status: dict[str, Any] = field(default_factory=dict)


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

    def async_on_unload(self, _cancel: Any) -> None:
        return None


def test_supports_maintenance_action_requires_agent_capability_and_token() -> None:
    entry = _FakeEntry(
        data={CONF_MAINTENANCE_TOKEN: "maintenance-token"},
        runtime_data=_FakeRuntimeData(
            {
                "maintenance": {
                    "supported": True,
                    "ssh_start": True,
                    "reboot": True,
                    "agent_remove": True,
                    "agent_restart": True,
                    "firewall_apply": True,
                }
            }
        ),
    )

    assert maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "ssh_start",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )
    assert maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "reboot",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )
    assert maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "agent_remove",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )
    assert maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "agent_restart",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )
    assert not maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "ssh_stop",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )
    assert maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "firewall_apply",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )


def test_supports_maintenance_action_rejects_missing_token() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            {"maintenance": {"supported": True, "ssh_start": True}}
        ),
    )

    assert not maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "ssh_start",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )


def test_supports_maintenance_action_rejects_missing_capability() -> None:
    entry = _FakeEntry(data={CONF_MAINTENANCE_TOKEN: "maintenance-token"})

    assert not maintenance_action_is_supported(
        entry.runtime_data.capabilities,
        "ssh_start",
        entry.data.get(CONF_MAINTENANCE_TOKEN),
    )


def test_maintenance_action_advertised_does_not_require_ha_token() -> None:
    capabilities = {"maintenance": {"supported": True, "ssh_start": True}}

    assert maintenance_action_is_advertised(capabilities, "ssh_start")
    assert not maintenance_action_is_supported(capabilities, "ssh_start", "")


def test_maintenance_buttons_are_always_created_but_capability_gated() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={
                    "maintenance": {
                    "supported": True,
                    "agent_remove": False,
                    "agent_restart": False,
                    "gui_reload": False,
                    "reboot": False,
                }
                }
            )
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        maintenance_entities = {
            entity.entity_description.key: entity
            for entity in entities
            if isinstance(entity, C300XMaintenanceButton)
        }
        assert set(maintenance_entities) == {"reload_gui", "remove_agent", "restart_agent", "reboot"}
        assert all(not entity.available for entity in maintenance_entities.values())

        entry.runtime_data.capabilities["maintenance"]["agent_remove"] = True
        entry.runtime_data.capabilities["maintenance"]["agent_restart"] = True
        entry.runtime_data.capabilities["maintenance"]["gui_reload"] = True
        entry.runtime_data.capabilities["maintenance"]["reboot"] = True
        assert all(entity.available for entity in maintenance_entities.values())

    asyncio.run(_run())


def test_setup_entry_adds_the_stair_light_and_leaves_doors_to_the_outdoor_units() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={
                    "stair_light": {"supported": True},
                    "locks": {"supported": True, "locks": [{"id": "default", "name": "default"}]},
                },
            ),
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        assert any(isinstance(entity, C300XStairLightButton) for entity in entities)
        # Each outdoor unit has its own door button (tests/test_outdoor_unit_entities.py).
        assert not any("door_unlock" in str(entity.unique_id) for entity in entities)

    asyncio.run(_run())


def test_remove_agent_button_is_created_without_agent_capabilities() -> None:
    async def _run() -> None:
        entry = _FakeEntry()
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        remove_agent = next(
            entity
            for entity in entities
            if _is_button(entity, "remove_agent")
        )
        assert remove_agent.entity_registry_enabled_default is False
        assert remove_agent.available is False

    asyncio.run(_run())


def test_activation_buttons_are_created_from_agent_discovery() -> None:
    async def _run() -> None:
        api = _FakeMemoApi()
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={"activations": {"supported": True}},
                api=api,
            )
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        activation_buttons = [
            entity
            for entity in entities
            if isinstance(entity, C300XDeviceActivationButton)
        ]
        assert len(activation_buttons) == 1
        button = activation_buttons[0]
        assert button._attr_name == "Front lock"
        assert button._attr_icon == "mdi:lock-open-variant"
        assert button.extra_state_attributes == {
            "activation_id": "front_lock",
            "activation_type": "lock",
            "address_mode": "manual",
            "address": "20",
            "source": "config",
            "unit": None,
        }

        await button.async_press()

        assert api.activation_calls == ["front_lock"]

    asyncio.run(_run())


def test_the_station_has_one_stair_light_button() -> None:
    def stair_light(item_id: str, address: str, source: str) -> dict[str, Any]:
        return {"id": item_id, "name": item_id, "type": "stair_light", "address_mode": "manual",
                "address": address, "source": source, "executable": True, "unit": None}

    def buttons(options: dict[str, Any], *items: dict[str, Any], stair_light_supported: bool = True) -> list[Any]:
        class _Api(_FakeMemoApi):
            async def async_activations(self) -> dict[str, Any]:
                return {"enabled": True, "supported": True, "items": list(items)}

        capabilities: dict[str, Any] = {"activations": {"supported": True}}
        if stair_light_supported:
            capabilities["stair_light"] = {"supported": True, "default_address": ""}
        entry = _FakeEntry(options=options, runtime_data=_FakeRuntimeData(capabilities=capabilities, api=_Api()))
        entities: list[Any] = []
        asyncio.run(async_setup_entry(_FakeHass(), entry, entities.extend))  # type: ignore[arg-type]
        return entities

    def activations(entities: list[Any]) -> dict[str, str | None]:
        return {
            entity._activation_id: entity.icon
            for entity in entities
            if isinstance(entity, C300XDeviceActivationButton)
        }

    porch = stair_light("porch", "15", "config")
    # Automatic: the station's own stair light is where the agent switches
    # the Stair light button's light.
    automatic = buttons(
        {CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO},
        stair_light("station_stair_light", "11", "station"), porch,
    )
    assert sum(isinstance(entity, C300XStairLightButton) for entity in automatic) == 1
    assert activations(automatic) == {"porch": "mdi:lightbulb-on"}
    # Manual: the generated item is at the address the user set. The station's
    # items are read in Manual too; its stair light is listed where the agent
    # has it and gets no button either.
    actuator = {**stair_light("station_actuator_26", "26", "station"), "type": "actuator"}
    manual = buttons(
        {CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
         CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "01", CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "02"},
        stair_light("stair_light", "12", "config"), porch,
        stair_light("station_stair_light", "11", "station"), actuator,
    )
    assert sum(isinstance(entity, C300XStairLightButton) for entity in manual) == 1
    assert activations(manual) == {"porch": "mdi:lightbulb-on", "station_actuator_26": "mdi:electric-switch"}
    # Without the Stair light button the station's light keeps its own.
    alone = buttons({}, stair_light("station_stair_light", "11", "station"), stair_light_supported=False)
    assert not any(isinstance(entity, C300XStairLightButton) for entity in alone)
    assert activations(alone) == {"station_stair_light": "mdi:lightbulb-on"}


def test_the_stair_light_button_tracks_the_address_the_agent_switches() -> None:
    # The agent reports where it switches the light without an address: its
    # configured default, else the station's own. A discovered item is no source.
    def address(options: dict[str, Any], reported: str) -> str | None:
        runtime = _FakeRuntimeData(capabilities={"stair_light": {"supported": True, "default_address": reported}})
        runtime.activations = {"items": [{"id": "station_stair_light", "type": "stair_light",  # type: ignore[attr-defined]
                                          "address": "13", "source": "station"}]}
        return C300XStairLightButton(_FakeEntry(options=options, runtime_data=runtime))._stair_light_address()

    manual = {CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
              CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "01", CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "02"}
    assert address({}, "11") == "11"
    assert address(manual, "11") == "12"
    assert address({}, "") is None


def test_the_stair_light_button_asks_for_its_address_after_a_press(monkeypatch: pytest.MonkeyPatch) -> None:
    # Its agent started before the station wrote conf.xml and reported none.
    # Home Assistant's own press then gets 503 stair_light_address_unknown, so
    # the light is lit by presses at the station, which the agent reports.
    from custom_components.bticino_c300x import entity as base_entity

    class _Timer:
        """Notifies as StairLightTimer does: on only when the address was off."""

        def __init__(self) -> None:
            self.targets: list[Any] = []
            self.lit: set[str] = set()

        def subscribe(self, target: Any) -> Any:
            self.targets.append(target)
            return lambda: None

        def is_on(self, address: str) -> bool:
            return address in self.lit

        def _notify(self, address: str, on: bool) -> None:
            for target in self.targets:
                target(address, on)

        def pulse(self, address: str) -> None:
            if address not in self.lit:
                self.lit.add(address)
                self._notify(address, True)

        def expire(self, address: str) -> None:
            self.lit.discard(address)
            self._notify(address, False)

    class _Api:
        """The first read waits for the gate; conf.xml is written after the second."""

        def __init__(self) -> None:
            self.reads = 0
            self.gate = asyncio.Event()

        async def async_validate_setup(self) -> dict[str, Any]:
            self.reads += 1
            if self.reads == 1:
                await self.gate.wait()
            address = "11" if self.reads >= 3 else ""
            return {"capabilities": {"stair_light": {"supported": True, "default_address": address}}}

    async def _run() -> None:
        timer, api = _Timer(), _Api()
        runtime = _FakeRuntimeData(capabilities={"stair_light": {"supported": True, "default_address": ""}})
        runtime.api = api  # type: ignore[assignment]
        runtime.event_state = types.SimpleNamespace(stair_light_timer=timer)  # type: ignore[attr-defined]
        entry = _FakeEntry(runtime_data=runtime)
        tasks: list[asyncio.Task[None]] = []
        # Started eagerly, as Home Assistant does: a read may end before it is stored.
        entry.async_create_background_task = (  # type: ignore[attr-defined]
            lambda _hass, coro, _name: tasks.append(asyncio.Task(coro, loop=asyncio.get_running_loop(), eager_start=True)) or tasks[-1]
        )
        monkeypatch.setattr(base_entity, "async_dispatcher_connect", lambda *_args: lambda: None)
        light = C300XStairLightButton(entry)  # type: ignore[arg-type]
        light.hass = _FakeHass()  # type: ignore[assignment]
        writes: list[dict[str, Any] | None] = []
        light.async_write_ha_state = lambda: writes.append(light.extra_state_attributes)  # type: ignore[method-assign]
        await light.async_added_to_hass()
        assert light.extra_state_attributes is None

        # A press at the station; the agent still has no conf.xml to read.
        timer.pulse("11")
        assert api.reads == 1
        # Another address lit while that read is in flight: no second read.
        timer.pulse("12")
        assert (api.reads, len(tasks)) == (1, 1)
        api.gate.set()
        await asyncio.gather(*tasks)
        assert (api.reads, light.extra_state_attributes) == (1, None)
        # Pressed again while lit: the timer only restarts, nothing is read.
        timer.pulse("11")
        assert api.reads == 1
        # A light going off is no press: nothing is read.
        timer.expire("11")
        assert api.reads == 1
        timer.expire("12")
        assert api.reads == 1

        # The next press; this read ends at once, still without conf.xml.
        timer.pulse("11")
        assert api.reads == 2
        await asyncio.gather(*tasks)
        assert light.extra_state_attributes is None
        timer.expire("11")
        assert api.reads == 2

        # A read that ended at once does not hold back the next: conf.xml is there now.
        timer.pulse("11")
        await asyncio.gather(*tasks)
        assert api.reads == 3
        assert light.extra_state_attributes == {"stair_light_on": True}
        assert writes[-1] == {"stair_light_on": True}
        # Known now: later presses read nothing again.
        timer.expire("11")
        timer.pulse("11")
        assert (api.reads, len(tasks)) == (3, 3)

    asyncio.run(_run())


def test_activation_discovery_ignores_agent_failures() -> None:
    async def _run() -> None:
        for error in (
            C300XAgentApiUnsupportedError("unsupported"),
            C300XAgentApiError("failed"),
        ):
            entry = _FakeEntry(
                runtime_data=_FakeRuntimeData(
                    capabilities={"activations": {"supported": True}},
                    api=_FailingMemoApi("activations", error),
                )
            )
            entities: list[Any] = []

            await async_setup_entry(
                _FakeHass(),  # type: ignore[arg-type]
                entry,  # type: ignore[arg-type]
                entities.extend,
            )

            assert not any(
                isinstance(entity, C300XDeviceActivationButton) for entity in entities
            )
            assert entry.runtime_data.activations == {
                "enabled": False,
                "supported": False,
                "items": [],
            }

    asyncio.run(_run())


def test_device_activation_button_translates_agent_errors() -> None:
    async def _run() -> None:
        for error in (
            C300XAgentApiUnsupportedError("unsupported"),
            C300XAgentApiError("failed"),
        ):
            entry = _FakeEntry(
                runtime_data=_FakeRuntimeData(
                    api=_FailingMemoApi("run_device_activation", error)
                )
            )
            button = C300XDeviceActivationButton(
                entry,  # type: ignore[arg-type]
                {"id": "front_lock", "name": "Front lock", "executable": True},
            )

            try:
                await button.async_press()
            except HOME_ASSISTANT_ERROR:
                pass
            else:
                raise AssertionError("activation agent error was not translated")

    asyncio.run(_run())


def test_stop_doorbell_video_button_is_created_for_video_capability() -> None:
    async def _run() -> None:
        calls: list[str] = []

        class _Api(_FakeMemoApi):
            async def async_stop_doorbell_video(self) -> dict[str, Any]:
                calls.append("agent_stop")
                return await super().async_stop_doorbell_video()

        api = _Api()

        async def _prepare_stop() -> None:
            calls.append("prepare_stop")

        entry = _FakeEntry(
            data={CONF_VIDEO_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities={"doorbell_video": {"supported": True}},
                api=api,
                resources=C300XRuntimeResources(
                    prepare_doorbell_video_stop=_prepare_stop
                ),
            ),
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        stop_button = next(
            entity
            for entity in entities
            if isinstance(entity, C300XStopDoorbellVideoButton)
        )
        assert stop_button.available is True

        await stop_button.async_press()

        assert api.stop_video_calls == 1
        assert calls == ["prepare_stop", "agent_stop"]

    asyncio.run(_run())


def test_stop_doorbell_video_button_translates_agent_errors() -> None:
    async def _run() -> None:
        for error in (
            C300XAgentApiUnsupportedError("unsupported"),
            C300XAgentApiError("failed"),
        ):
            entry = _FakeEntry(
                data={CONF_VIDEO_ENABLED: True},
                runtime_data=_FakeRuntimeData(
                    capabilities={"doorbell_video": {"supported": True}},
                    api=_FailingMemoApi("stop_doorbell_video", error)
                )
            )
            button = C300XStopDoorbellVideoButton(entry)  # type: ignore[arg-type]

            try:
                await button.async_press()
            except HOME_ASSISTANT_ERROR:
                pass
            else:
                raise AssertionError("stop-video agent error was not translated")

    asyncio.run(_run())


def test_stop_doorbell_video_button_requires_enabled_video() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            data={CONF_VIDEO_ENABLED: False},
            runtime_data=_FakeRuntimeData(
                capabilities={"doorbell_video": {"supported": True}},
                api=_FakeMemoApi(),
            ),
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        assert not any(
            isinstance(entity, C300XStopDoorbellVideoButton) for entity in entities
        )

    asyncio.run(_run())


def test_c100x_standalone_buttons_do_not_need_video_or_actuate_on_setup(monkeypatch) -> None:
    from unittest.mock import AsyncMock

    async def run() -> None:
        entry = _FakeEntry(title="C100X", data={CONF_VIDEO_ENABLED: False}, runtime_data=_FakeRuntimeData(
            capabilities={"stair_light": {"supported": True}, "locks": {
                "supported": True, "locks": [{"id": "entry", "name": "Entry"}],
            }},
        ))
        hass = _FakeHass()
        stair = AsyncMock()
        monkeypatch.setattr(button_module, "async_trigger_stair_light", stair)
        entities: list[Any] = []
        await async_setup_entry(hass, entry, entities.extend)  # type: ignore[arg-type]
        stair.assert_not_awaited()
        light_button, = [e for e in entities if isinstance(e, C300XStairLightButton)]
        light_button.hass = hass
        await light_button.async_press()
        stair.assert_awaited_once_with(hass, entry)

    asyncio.run(run())


def test_action_buttons_translate_executor_agent_errors(monkeypatch) -> None:  # noqa: ANN001
    async def _run() -> None:
        for button_class, patched_name, expected_call in [
            (C300XStairLightButton, "async_trigger_stair_light", "stair"),
        ]:
            for error in (
                C300XAgentApiUnsupportedError("unsupported"),
                C300XAgentApiError("failed"),
            ):
                calls: list[str] = []

                def _make_failing(
                    target_calls: list[str],
                    call_name: str,
                    raised_error: Exception,
                ) -> Any:
                    async def _failing(*_args: Any, **_kwargs: Any) -> None:
                        target_calls.append(call_name)
                        raise raised_error

                    return _failing

                monkeypatch.setattr(
                    "custom_components.bticino_c300x.button." + patched_name,
                    _make_failing(calls, expected_call, error),
                )
                entry = _FakeEntry()
                button = button_class(entry)  # type: ignore[call-arg,arg-type]
                button.hass = _FakeHass()

                try:
                    await button.async_press()
                except HOME_ASSISTANT_ERROR:
                    assert calls == [expected_call]
                else:
                    raise AssertionError("executor agent error was not translated")

    asyncio.run(_run())


def test_qml_patch_apply_reports_transient_patching_status() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            qml_status={"available": True, "patched": True, "state": "patched"}
        )
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                api=api,
                qml_patch_status={
                    "available": True,
                    "patched": False,
                    "state": "original",
                    "core_patched": True,
                    "core_state": "patched",
                    "gui_running": True,
                },
            )
        )
        states: list[dict[str, Any]] = []

        await async_apply_qml_patch_and_confirm(
            entry,  # type: ignore[arg-type]
            lambda: states.append(dict(entry.runtime_data.qml_patch_status)),
        )

        assert [state["state"] for state in states] == ["patching", "patched"]
        assert states[0]["patched"] is None
        assert states[0]["core_patched"] is True
        assert states[0]["core_state"] == "patched"
        assert states[0]["gui_running"] is True

    asyncio.run(_run())


def test_qml_patch_restore_reports_transient_restoring_status() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            qml_status={"available": True, "patched": False, "state": "original"}
        )
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                api=api,
                qml_patch_status={
                    "available": True,
                    "patched": True,
                    "state": "patched",
                    "core_patched": True,
                    "core_state": "patched",
                },
            )
        )
        states: list[dict[str, Any]] = []

        await async_restore_qml_patch_and_confirm(
            entry,  # type: ignore[arg-type]
            lambda: states.append(dict(entry.runtime_data.qml_patch_status)),
        )

        assert [state["state"] for state in states] == ["restoring", "original"]
        assert states[0]["patched"] is None
        assert states[0]["core_patched"] is True
        assert states[0]["core_state"] == "patched"

    asyncio.run(_run())


def test_qml_core_patch_apply_reports_transient_core_status() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                api=_FakeMemoApi(),
                qml_patch_status={
                    "available": True,
                    "patched": False,
                    "state": "original",
                    "core_patched": False,
                    "core_state": "original",
                },
            )
        )
        states: list[dict[str, Any]] = []

        await async_apply_qml_core_patch_and_confirm(
            entry,  # type: ignore[arg-type]
            lambda: states.append(dict(entry.runtime_data.qml_patch_status)),
        )

        assert [state["core_state"] for state in states] == [
            "core_patching",
            "patched",
        ]
        assert states[0]["patched"] is False
        assert states[0]["state"] == "original"
        assert states[0]["core_patched"] is None

    asyncio.run(_run())


def test_reload_gui_button_calls_maintenance_api() -> None:
    async def _run() -> None:
        api = _FakeMemoApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        button = C300XMaintenanceButton(entry, MAINTENANCE_BUTTONS["reload_gui"])  # type: ignore[arg-type]

        await button.async_press()

        assert api.reload_gui_calls == 1

    asyncio.run(_run())


def test_remove_agent_button_calls_maintenance_api() -> None:
    async def _run() -> None:
        api = _FakeMemoApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        button = C300XMaintenanceButton(entry, MAINTENANCE_BUTTONS["remove_agent"])  # type: ignore[arg-type]
        button.hass = _FakeHass()

        await button.async_press()

        assert api.remove_agent_calls == 1

    asyncio.run(_run())


def test_restart_agent_button_calls_maintenance_api() -> None:
    async def _run() -> None:
        api = _FakeMemoApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        button = C300XMaintenanceButton(entry, MAINTENANCE_BUTTONS["restart_agent"])  # type: ignore[arg-type]
        button.hass = _FakeHass()

        await button.async_press()

        assert api.restart_agent_calls == 1

    asyncio.run(_run())


def test_reboot_button_calls_maintenance_api() -> None:
    async def _run() -> None:
        api = _FakeMemoApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        button = C300XMaintenanceButton(entry, MAINTENANCE_BUTTONS["reboot"])  # type: ignore[arg-type]

        await button.async_press()

        assert api.reboot_calls == 1

    asyncio.run(_run())


def test_maintenance_buttons_translate_agent_errors() -> None:
    async def _run() -> None:
        button_cases = [
            ("reboot", "reboot", "The installed C300X device agent does not support rebooting",
             "C300X device-agent maintenance command failed"),
            ("remove_agent", "remove_agent", "The installed C300X device agent does not support removal",
             "C300X native-agent removal command failed"),
            ("restart_agent", "restart_agent", "The installed C300X device agent does not support restarting",
             "C300X native-agent restart command failed"),
            ("reload_gui", "reload_gui", "The installed C300X device agent does not support Display reload",
             "C300X Display reload command failed"),
        ]
        for key, method, unsupported, failed in button_cases:
            for error, message in (
                (C300XAgentApiUnsupportedError("unsupported"), unsupported),
                (C300XAgentApiError("failed"), failed),
            ):
                entry = _FakeEntry(
                    runtime_data=_FakeRuntimeData(api=_FailingMemoApi(method, error))
                )
                button = C300XMaintenanceButton(entry, MAINTENANCE_BUTTONS[key])  # type: ignore[arg-type]
                button.hass = _FakeHass()

                try:
                    await button.async_press()
                except HOME_ASSISTANT_ERROR as raised:
                    assert str(raised) == message
                    assert raised.__cause__ is error
                else:
                    raise AssertionError(f"{method} agent error was not translated")

    asyncio.run(_run())


def test_activation_icon_maps_known_and_unknown_types() -> None:
    assert _activation_icon("actuator") == "mdi:electric-switch"
    assert _activation_icon("stair_light") == "mdi:lightbulb-on"
    assert _activation_icon("scenario") == "mdi:play-box"
    assert _activation_icon("unknown") == "mdi:gesture-tap-button"


def test_memo_delete_support_requires_agent_capability() -> None:
    assert memo_delete_supported({"memos": {"supported": True, "delete": True}})
    assert not memo_delete_supported({"memos": {"supported": True}})
    assert not memo_delete_supported({"memos": False})


def test_video_message_delete_support_requires_agent_capability() -> None:
    assert answering_machine_message_delete_supported(
        {
            "answering_machine": {
                "supported": True,
                "messages": {"supported": True, "delete": True},
            }
        }
    )
    assert not answering_machine_message_delete_supported(
        {
            "answering_machine": {
                "supported": True,
                "messages": {"supported": True},
            }
        }
    )


def test_delete_buttons_require_active_gui_function_patch() -> None:
    async def _run() -> None:
        capabilities = {
            "answering_machine": {
                "supported": True,
                "messages": {"supported": True, "delete": True},
            },
            "memos": {"supported": True, "delete": True},
        }
        unpatched_entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities=capabilities,
                qml_patch_status={"available": True, "patched": False},
            )
        )
        patched_entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities=capabilities,
                qml_patch_status={"available": True, "patched": True},
            )
        )
        disabled_entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: False},
            runtime_data=_FakeRuntimeData(
                capabilities=capabilities,
                qml_patch_status={"available": True, "patched": True},
            ),
        )
        unpatched_entities: list[Any] = []
        patched_entities: list[Any] = []
        disabled_entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            unpatched_entry,  # type: ignore[arg-type]
            unpatched_entities.extend,
        )
        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            patched_entry,  # type: ignore[arg-type]
            patched_entities.extend,
        )
        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            disabled_entry,  # type: ignore[arg-type]
            disabled_entities.extend,
        )

        assert any(
            isinstance(entity, C300XDeleteLatestVideoMessageButton)
            for entity in unpatched_entities
        )
        assert any(
            isinstance(entity, C300XDeleteLatestTextMemoButton)
            for entity in unpatched_entities
        )
        assert not next(
            entity
            for entity in unpatched_entities
            if isinstance(entity, C300XDeleteLatestTextMemoButton)
        ).available
        assert not any(
            isinstance(entity, C300XDeleteLatestVideoMessageButton)
            for entity in disabled_entities
        )
        assert not any(
            isinstance(entity, C300XDeleteLatestTextMemoButton)
            for entity in disabled_entities
        )
        assert any(
            isinstance(entity, C300XDeleteLatestVideoMessageButton)
            for entity in patched_entities
        )
        assert any(
            isinstance(entity, C300XDeleteLatestTextMemoButton)
            for entity in patched_entities
        )
        assert any(
            isinstance(entity, C300XDeleteLatestVoiceMemoButton)
            for entity in patched_entities
        )

    asyncio.run(_run())


def test_delete_buttons_require_agent_delete_capabilities() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True, "delete": False},
                    },
                    "memos": {"supported": True, "delete": False},
                },
                qml_patch_status={"available": True, "patched": True},
            ),
        )
        entities: list[Any] = []

        await async_setup_entry(
            _FakeHass(),  # type: ignore[arg-type]
            entry,  # type: ignore[arg-type]
            entities.extend,
        )

        assert not any(
            isinstance(entity, C300XDeleteLatestVideoMessageButton)
            for entity in entities
        )
        assert not any(
            isinstance(entity, C300XDeleteLatestTextMemoButton)
            for entity in entities
        )
        assert not any(
            isinstance(entity, C300XDeleteLatestVoiceMemoButton)
            for entity in entities
        )

    asyncio.run(_run())


def test_delete_latest_video_message_button_deletes_and_refreshes() -> None:
    async def _run() -> None:
        refreshed_messages = {
            "available": True,
            "total": 0,
            "unread": 0,
            "read": 0,
            "messages": [],
        }
        api = _FakeMemoApi(refreshed_video_messages=refreshed_messages)
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True, "delete": True},
                    }
                },
                qml_patch_status={"available": True, "patched": True},
                answering_machine_messages={
                    "available": True,
                    "total": 2,
                    "unread": 1,
                    "messages": [
                        {
                            "id": "message_old",
                            "has_video": True,
                            "unix_time": 1709990000,
                        },
                        {
                            "id": "message_new",
                            "has_video": True,
                            "unix_time": 1710000122,
                            "iso_time": "2024-03-09T16:02:02Z",
                            "read": False,
                            "media_mime_type": "video/x-msvideo",
                            "media_size": 42,
                        },
                    ],
                },
            )
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        assert entity.available is True
        assert entity.extra_state_attributes["latest_message_id"] == "message_new"
        assert entity.extra_state_attributes["has_message"] is True

        await entity.async_press()

        assert api.video_delete_calls == ["message_new"]
        assert api.video_messages_calls == 1
        assert entry.runtime_data.answering_machine_messages == refreshed_messages
        assert entry.runtime_data.answering_machine_messages_updated_at is not None
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_text_memo_button_deletes_and_refreshes() -> None:
    async def _run() -> None:
        refreshed_memos = {
            "available": True,
            "total": 1,
            "text_total": 0,
            "voice_total": 1,
            "memos": [{"id": "voice/memo_1", "kind": "voice"}],
        }
        api = _FakeMemoApi(refreshed_memos=refreshed_memos)
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={
                    "available": True,
                    "total": 3,
                    "text_total": 2,
                    "voice_total": 1,
                    "memos": [
                        {
                            "id": "text/older",
                            "kind": "text",
                            "unix_time": 1709990000,
                        },
                        {
                            "id": "text/newer",
                            "kind": "text",
                            "unix_time": 1710000122,
                            "text": "new memo",
                        },
                        {"id": "voice/memo_1", "kind": "voice"},
                    ],
                },
            )
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        assert entity.available is True
        assert entity.extra_state_attributes["latest_memo_id"] == "text/newer"
        assert entity.extra_state_attributes["has_memo"] is True

        await entity.async_press()

        assert api.delete_calls == ["text/newer"]
        assert api.memos_calls == 1
        assert entry.runtime_data.memos == refreshed_memos
        assert entry.runtime_data.memos_updated_at is not None
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_voice_memo_button_deletes_and_refreshes() -> None:
    async def _run() -> None:
        refreshed_memos = {
            "available": True,
            "total": 1,
            "text_total": 1,
            "voice_total": 0,
            "memos": [{"id": "text/memo_1", "kind": "text"}],
        }
        api = _FakeMemoApi(refreshed_memos=refreshed_memos)
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={
                    "available": True,
                    "total": 3,
                    "text_total": 1,
                    "voice_total": 2,
                    "memos": [
                        {"id": "text/memo_1", "kind": "text"},
                        {
                            "id": "voice/older",
                            "kind": "voice",
                            "unix_time": 1709990000,
                        },
                        {
                            "id": "voice/newer",
                            "kind": "voice",
                            "unix_time": 1710000122,
                            "has_audio": True,
                        },
                    ],
                },
            )
        )
        entity = C300XDeleteLatestVoiceMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        assert entity.available is True
        assert entity.extra_state_attributes["latest_memo_id"] == "voice/newer"
        assert entity.extra_state_attributes["has_memo"] is True

        await entity.async_press()

        assert api.delete_calls == ["voice/newer"]
        assert api.memos_calls == 1
        assert entry.runtime_data.memos == refreshed_memos
        assert entry.runtime_data.memos_updated_at is not None
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_text_memo_button_noops_when_missing_memo() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            refreshed_memos={
                "available": True,
                "total": 0,
                "text_total": 0,
                "voice_total": 0,
                "memos": [],
            },
        )
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={"available": True, "memos": []},
            )
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        assert entity.available is True

        await entity.async_press()

        assert api.delete_calls == []
        assert api.memos_calls == 1
        assert entry.runtime_data.memos_updated_at is not None
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_text_memo_button_translates_refresh_failure() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=_FailingMemoApi("memos", C300XAgentApiError("failed")),
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={"available": True, "memos": []},
            ),
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        try:
            await entity.async_press()
        except HOME_ASSISTANT_ERROR:
            assert entity.available is True
            task = entry.runtime_data.resources.memos_refresh_task
            assert task is not None
            task.cancel()
        else:
            raise AssertionError("memo refresh failure was not translated")

    asyncio.run(_run())


def test_delete_latest_video_message_button_noops_when_missing_message() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            refreshed_video_messages={
                "available": True,
                "total": 0,
                "unread": 0,
                "messages": [],
            },
        )
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True, "delete": True},
                    }
                },
                qml_patch_status={"available": True, "patched": True},
                answering_machine_messages={"available": True, "messages": []},
            ),
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        await entity.async_press()

        assert api.video_delete_calls == []
        assert api.video_messages_calls == 1
        assert entry.runtime_data.answering_machine_messages_updated_at is not None
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_video_message_button_translates_refresh_failure() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=_FailingMemoApi(
                    "answering_machine_messages",
                    C300XAgentApiError("failed"),
                ),
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True, "delete": True},
                    }
                },
                qml_patch_status={"available": True, "patched": True},
                answering_machine_messages={"available": True, "messages": []},
            ),
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        try:
            await entity.async_press()
        except HOME_ASSISTANT_ERROR:
            assert entity.available is True
            task = entry.runtime_data.resources.answering_machine_messages_refresh_task
            assert task is not None
            task.cancel()
        else:
            raise AssertionError("video-message refresh failure was not translated")

    asyncio.run(_run())


def test_delete_latest_buttons_translate_delete_failures() -> None:
    async def _run() -> None:
        cases = [
            (
                C300XDeleteLatestTextMemoButton,
                "delete_memo",
                _FakeRuntimeData(
                    api=_FailingMemoApi("delete_memo", C300XAgentApiError("failed")),
                    capabilities={"memos": {"supported": True, "delete": True}},
                    qml_patch_status={"available": True, "patched": True},
                    memos={
                        "available": True,
                        "text_total": 1,
                        "memos": [{"id": "text/memo_1", "kind": "text"}],
                    },
                ),
            ),
            (
                C300XDeleteLatestVideoMessageButton,
                "delete_answering_machine_message",
                _FakeRuntimeData(
                    api=_FailingMemoApi(
                        "delete_answering_machine_message",
                        C300XAgentApiUnsupportedError("unsupported"),
                    ),
                    capabilities={
                        "answering_machine": {
                            "supported": True,
                            "messages": {"supported": True, "delete": True},
                        }
                    },
                    qml_patch_status={"available": True, "patched": True},
                    answering_machine_messages={
                        "available": True,
                        "total": 1,
                        "messages": [{"id": "message_1", "has_video": True}],
                    },
                ),
            ),
        ]
        for button_class, _method, runtime_data in cases:
            entry = _FakeEntry(
                options={CONF_DEVICE_UI_ENABLED: True},
                runtime_data=runtime_data,
            )
            button = button_class(entry)  # type: ignore[call-arg,arg-type]
            button.hass = _FakeHass()

            try:
                await button.async_press()
            except HOME_ASSISTANT_ERROR:
                pass
            else:
                raise AssertionError("delete failure was not translated")

    asyncio.run(_run())


def test_delete_latest_buttons_translate_unsupported_memo_delete() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=_FailingMemoApi(
                    "delete_memo",
                    C300XAgentApiUnsupportedError("unsupported"),
                ),
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={
                    "available": True,
                    "text_total": 1,
                    "memos": [{"id": "text/memo_1", "kind": "text"}],
                },
            ),
        )
        button = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        button.hass = _FakeHass()

        try:
            await button.async_press()
        except HOME_ASSISTANT_ERROR:
            pass
        else:
            raise AssertionError("unsupported memo delete was not translated")

    asyncio.run(_run())


def test_delete_latest_text_memo_button_ignores_stale_refresh_failure() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={"available": True, "memos": []},
        )
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    entity._attr_available = False

    assert entity.available is False


def test_delete_latest_text_memo_button_stays_available_before_cache_warmup() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={"available": True, "memos": []},
        )
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.available is True


def test_delete_latest_text_memo_button_stays_available_when_loaded_store_empty() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={
                "available": True,
                "total": 0,
                "text_total": 0,
                "voice_total": 0,
                "memos": [],
            },
            memos_updated_at=object(),
        )
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.available is True


def test_delete_latest_memo_buttons_noop_for_missing_kind() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={
                "available": True,
                "total": 1,
                "text_total": 1,
                "voice_total": 0,
                "memos": [{"id": "text/memo_1", "kind": "text"}],
            },
        )
    )

    text_button = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
    voice_button = C300XDeleteLatestVoiceMemoButton(entry)  # type: ignore[arg-type]

    assert text_button.available is True
    assert voice_button.available is True


def test_delete_latest_video_message_button_stays_available_without_message() -> None:
    empty_entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={
                "answering_machine": {
                    "supported": True,
                    "messages": {"supported": True, "delete": True},
                }
            },
            qml_patch_status={"available": True, "patched": True},
            answering_machine_messages={
                "available": True,
                "total": 0,
                "unread": 0,
                "messages": [],
            },
        )
    )
    message_entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities=empty_entry.runtime_data.capabilities,
            qml_patch_status={"available": True, "patched": True},
            answering_machine_messages={
                "available": True,
                "total": 1,
                "unread": 1,
                "messages": [{"id": "message_1", "has_video": True}],
            },
        )
    )

    empty_button = C300XDeleteLatestVideoMessageButton(empty_entry)  # type: ignore[arg-type]
    message_button = C300XDeleteLatestVideoMessageButton(message_entry)  # type: ignore[arg-type]

    assert empty_button.available is True
    assert message_button.available is True


def test_delete_latest_video_button_stays_available_before_cache_warmup() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={
                "answering_machine": {
                    "supported": True,
                    "messages": {"supported": True, "delete": True},
                }
            },
            qml_patch_status={"available": True, "patched": True},
            answering_machine_messages={},
        )
    )
    entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]

    assert entity.available is True


def test_delete_latest_video_button_update_sets_availability() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                api=_FakeMemoApi(
                    refreshed_video_messages={
                        "available": False,
                        "messages": [],
                    }
                ),
            ),
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]

        await entity.async_update()

        assert entity.available is False

    asyncio.run(_run())


def test_delete_latest_video_button_update_handles_refresh_failure() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                api=_FailingMemoApi(
                    "answering_machine_messages",
                    C300XAgentApiError("failed"),
                ),
            ),
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]

        await entity.async_update()

        assert entity.available is False

    asyncio.run(_run())


def test_delete_latest_memo_button_refreshes_from_agent_event_without_sensor() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            refreshed_memos={
                "available": True,
                "total": 1,
                "text_total": 1,
                "voice_total": 0,
                "memos": [{"id": "text/memo_1", "kind": "text"}],
            }
        )
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={"available": True, "memos": []},
            ),
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        entity._handle_agent_event(
            types.SimpleNamespace(
                data={"entry_id": entry.entry_id, "event_type": "memos_changed"}
            )
        )
        task = entry.runtime_data.resources.memos_refresh_task
        assert task is not None
        await task

        assert api.memos_calls == 1
        assert entity.available is True

    asyncio.run(_run())


def test_delete_latest_video_button_refreshes_from_agent_event_without_sensor() -> None:
    async def _run() -> None:
        api = _FakeMemoApi(
            refreshed_video_messages={
                "available": True,
                "total": 1,
                "unread": 1,
                "messages": [{"id": "message_1", "has_video": True}],
            }
        )
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True, "delete": True},
                    }
                },
                qml_patch_status={"available": True, "patched": True},
                answering_machine_messages={"available": True, "messages": []},
            ),
        )
        entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        entity._handle_agent_event(
            types.SimpleNamespace(
                data={
                    "entry_id": entry.entry_id,
                    "event_type": "answering_machine_messages_changed",
                }
            )
        )
        task = entry.runtime_data.resources.answering_machine_messages_refresh_task
        assert task is not None
        await task

        assert api.video_messages_calls == 1
        assert entity.available is True

    asyncio.run(_run())


def test_delete_button_callbacks_ignore_other_entries_and_refresh_on_own_entry() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={"available": True, "memos": []},
        ),
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    entity._handle_items_changed("other-entry")
    assert not getattr(entity, "wrote_state", False)

    entity._handle_qml_patch_changed("other-entry")
    assert not getattr(entity, "wrote_state", False)

    entity._handle_agent_event(
        types.SimpleNamespace(
            data={"entry_id": "other-entry", "event_type": "memos_changed"}
        )
    )
    assert entry.runtime_data.resources.memos_refresh_task is None

    entity._handle_items_changed(entry.entry_id)
    assert entity.wrote_state is True


def test_delete_video_button_callbacks_ignore_other_entries_and_refresh_on_own_entry() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={
                "answering_machine": {
                    "supported": True,
                    "messages": {"supported": True, "delete": True},
                }
            },
            qml_patch_status={"available": True, "patched": True},
            answering_machine_messages={"available": True, "messages": []},
        ),
    )
    entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]

    entity._handle_items_changed("other-entry")
    assert not getattr(entity, "wrote_state", False)

    entity._handle_qml_patch_changed("other-entry")
    assert not getattr(entity, "wrote_state", False)

    entity._handle_agent_event(
        types.SimpleNamespace(
            data={
                "entry_id": "other-entry",
                "event_type": "answering_machine_messages_changed",
            }
        )
    )
    assert entry.runtime_data.resources.answering_machine_messages_refresh_task is None

    entity._handle_items_changed(entry.entry_id)
    assert entity.wrote_state is True


def test_delete_latest_text_memo_button_is_unavailable_when_store_unavailable() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
            memos={"available": False, "memos": []},
        )
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.available is False


def test_delete_latest_memo_attributes_handle_non_dict_store() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            qml_patch_status={"available": True, "patched": True},
        ),
    )
    entry.runtime_data.memos = []  # type: ignore[assignment]
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.extra_state_attributes == {
        "kind": "text",
        "has_memo": False,
        "total": None,
        "latest_memo_id": None,
    }


def test_delete_latest_video_attributes_handle_non_dict_store() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={
                "answering_machine": {
                    "supported": True,
                    "messages": {"supported": True, "delete": True},
                }
            },
            qml_patch_status={"available": True, "patched": True},
        ),
    )
    entry.runtime_data.answering_machine_messages = []  # type: ignore[assignment]
    entity = C300XDeleteLatestVideoMessageButton(entry)  # type: ignore[arg-type]

    assert entity.extra_state_attributes == {
        "has_message": False,
        "total": None,
        "unread": None,
        "latest_message_id": None,
    }


def test_gui_required_delete_button_unavailable_when_agent_connection_is_down() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            connection_state=_FakeConnectionState(available=False),
            qml_patch_status={"available": True, "patched": True},
            memos={"available": True, "memos": []},
        ),
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.available is False


def test_delete_latest_text_memo_button_respects_connection_state() -> None:
    entry = _FakeEntry(
        options={CONF_DEVICE_UI_ENABLED: True},
        runtime_data=_FakeRuntimeData(
            capabilities={"memos": {"supported": True, "delete": True}},
            connection_state=_FakeConnectionState(available=False),
            qml_patch_status={"available": True, "patched": True},
            memos={"available": True, "memos": []},
        )
    )
    entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]

    assert entity.available is False


def test_delete_latest_text_memo_button_requires_display_patch_after_refresh() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=_FakeMemoApi(qml_status={"available": True, "patched": False}),
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": False},
                memos={
                    "available": True,
                    "text_total": 1,
                    "memos": [{"id": "text/memo_1", "kind": "text"}],
                },
            ),
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        try:
            await entity.async_press()
        except HOME_ASSISTANT_ERROR:
            assert entry.runtime_data.qml_patch_status["patched"] is False
        else:
            raise AssertionError("missing Display patch was not rejected")

    asyncio.run(_run())


def test_delete_button_recovers_after_a_failed_read_when_the_store_reads_again() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=_FailingMemoApi("memos", C300XAgentApiError("failed")),
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={"available": True, "memos": []},
            ),
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        with pytest.raises(HOME_ASSISTANT_ERROR):
            await entity.async_press()
        # A failed read on press does not lock the button: nothing would
        # unlock it, as no poll runs and no signal is sent. The background
        # refresh is scheduled instead.
        assert entity.available is True
        assert entry.runtime_data.resources.memos_refresh_task is not None
        entry.runtime_data.resources.memos_refresh_task.cancel()

        # A later refresh by anyone stores a readable payload and signals it.
        entry.runtime_data.memos = {
            "available": True,
            "memos": [{"id": "text/1", "kind": "text", "unix_time": 1}],
        }
        entity._handle_items_changed(entry.entry_id)

        assert entity.available is True

    asyncio.run(_run())


def test_delete_button_reports_success_when_only_the_reread_fails() -> None:
    class _DeleteWorksReadFails(_FakeMemoApi):
        async def async_memos(self) -> dict[str, Any]:
            self.memos_calls += 1
            raise C300XAgentApiError("timeout at 192.0.2.10")

    async def _run() -> None:
        api = _DeleteWorksReadFails()
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                api=api,
                capabilities={"memos": {"supported": True, "delete": True}},
                qml_patch_status={"available": True, "patched": True},
                memos={
                    "available": True,
                    "memos": [{"id": "text/1", "kind": "text", "unix_time": 1}],
                },
            ),
        )
        entity = C300XDeleteLatestTextMemoButton(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        await entity.async_press()

        assert api.delete_calls == ["text/1"]
        # The background refresh is what fetches the list again.
        assert entry.runtime_data.resources.memos_refresh_task is not None
        entry.runtime_data.resources.memos_refresh_task.cancel()

    asyncio.run(_run())


@pytest.mark.parametrize("model", ["C100X", "C300X"])
def test_a_c100x_gets_no_message_or_memo_delete_button(model: str) -> None:
    from c100x_answering_capabilities import C100X, C300X

    async def _run() -> list[Any]:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities=dict(C100X if model == "C100X" else C300X),
                qml_patch_status={"available": True, "patched": True},
            ),
        )
        entities: list[Any] = []
        await async_setup_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        return entities

    entities = asyncio.run(_run())
    for kind in (C300XDeleteLatestVideoMessageButton, C300XDeleteLatestTextMemoButton,
                 C300XDeleteLatestVoiceMemoButton):
        assert any(isinstance(entity, kind) for entity in entities) is (model == "C300X")


def test_an_agent_without_voice_memos_gets_no_voice_delete_button() -> None:
    async def _run() -> list[Any]:
        entry = _FakeEntry(
            options={CONF_DEVICE_UI_ENABLED: True},
            runtime_data=_FakeRuntimeData(
                capabilities={"memos": {"supported": True, "delete": True, "voice": False}},
                qml_patch_status={"available": True, "patched": True},
            ),
        )
        entities: list[Any] = []
        await async_setup_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        return entities

    entities = asyncio.run(_run())
    assert any(isinstance(entity, C300XDeleteLatestTextMemoButton) for entity in entities)
    assert not any(isinstance(entity, C300XDeleteLatestVoiceMemoButton) for entity in entities)


@pytest.mark.parametrize("model", ["C100X", "C300X"])
def test_only_a_c300x_gets_the_display_reload_button(model: str) -> None:
    async def _run() -> list[Any]:
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities={}))
        entry.runtime_data.agent_info = {"model": model}  # type: ignore[attr-defined]
        entities: list[Any] = []
        await async_setup_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        return entities

    entities = asyncio.run(_run())
    assert any(_is_button(entity, "reload_gui") for entity in entities) is (model == "C300X")
    assert any(_is_button(entity, "reboot") for entity in entities)


@pytest.mark.parametrize(("model", "reload_gui"), [("C100X", False), ("C300X", True), (None, True)])
def test_an_offline_c100x_entry_gets_no_display_reload_button(model: str | None, reload_gui: bool) -> None:
    """The model the agent last named decides while it does not answer."""

    from custom_components.bticino_c300x.device_profile import STATION_MODEL

    async def run() -> None:
        entry = _FakeEntry(data={STATION_MODEL: model} if model else {})
        entities: list[Any] = []
        await async_setup_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        assert any(_is_button(entity, "reload_gui") for entity in entities) is reload_gui

    asyncio.run(run())
