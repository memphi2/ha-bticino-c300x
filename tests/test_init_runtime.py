from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

import custom_components.bticino_c300x as integration
import custom_components.bticino_c300x.entry_locks as entry_locks
import custom_components.bticino_c300x.runtime_manager as runtime_manager
from custom_components.bticino_c300x import api_errors
from custom_components.bticino_c300x._api_calls import (
    normalize_calls,
    normalize_outdoor_units,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_TOKEN,
    CONF_ALARM_ENTITY_ID,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_DEVICE_UI_ENABLED,
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
    CONF_MAINTENANCE_TOKEN,
    CONF_SHARED_SECRET,
    CONF_STATION_ID,
    CONF_VIDEO_ENABLED,
    CONF_WEBHOOK_ID,
    DATA_RUNTIME_ENTRIES,
    DEVICE_ACTIVATION_MODE_AUTO,
    DEVICE_ACTIVATION_MODE_MANUAL,
    DOMAIN,
)
from custom_components.bticino_c300x.data import (
    C300XCallbackDiagnostics,
    C300XConnectionState,
    C300XOperationDiagnostics,
    C300XRuntimeDiagnostics,
    C300XRuntimeResources,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def snapshot_runtime_boundary(monkeypatch):
    """Runtime tests delegate snapshot storage/lifecycle to its focused tests."""
    from custom_components.bticino_c300x import snapshots

    setup = AsyncMock()
    monkeypatch.setattr(snapshots, "async_setup_snapshots", setup)
    return setup


def test_migrate_entry_generates_missing_setup_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[dict[str, Any]] = []
    entry = SimpleNamespace(
        data={"controller_host": "192.0.2.60"},
        options={},
        minor_version=1,
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_update_entry=lambda _entry, **kwargs: updates.append(kwargs)
        )
    )
    monkeypatch.setattr(integration.secrets, "token_urlsafe", lambda n: f"token-{n}")

    assert asyncio.run(integration.async_migrate_entry(hass, entry)) is True

    assert updates == [
        {
            "data": {
                "controller_host": "192.0.2.60",
                CONF_AGENT_HOST: "192.0.2.60",
                CONF_WEBHOOK_ID: "token-24",
                CONF_SHARED_SECRET: "token-32",
                CONF_EVENT_WEBHOOK_ID: "token-24",
                CONF_EVENT_WEBHOOK_TOKEN: "token-32",
            },
            "options": {},
            "version": 1,
            "minor_version": 4,
        }
    ]


def test_async_setup_registers_frontend_services_and_websocket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    blueprint_installer = types.ModuleType(
        "custom_components.bticino_c300x.blueprint_installer"
    )
    blueprint_installer.async_install_bundled_blueprints = (
        lambda _hass: _async_value(calls.append("blueprints"))
    )
    frontend = types.ModuleType("custom_components.bticino_c300x.frontend")
    frontend.async_setup_frontend = lambda _hass: _async_value(calls.append("frontend"))
    services = types.ModuleType("custom_components.bticino_c300x.services")
    services.async_setup_services = lambda _hass: _async_value(calls.append("services"))
    debug_ws = types.ModuleType("custom_components.bticino_c300x.debug_ws")
    debug_ws.async_register_debug_ws = lambda _hass: calls.append("debug-ws")
    camera = types.ModuleType("custom_components.bticino_c300x.camera")
    camera.async_register_home_call_ws = lambda _hass: calls.append("ws")
    ring_preview_ws = types.ModuleType("custom_components.bticino_c300x.camera_media.ring_preview_ws")
    ring_preview_ws.async_register_ring_preview_ws = lambda _hass: calls.append("ring-preview-ws")
    monkeypatch.setitem(
        sys.modules,
        "custom_components.bticino_c300x.blueprint_installer",
        blueprint_installer,
    )
    monkeypatch.setitem(
        sys.modules,
        "custom_components.bticino_c300x.frontend",
        frontend,
    )
    monkeypatch.setitem(
        sys.modules,
        "custom_components.bticino_c300x.services",
        services,
    )
    monkeypatch.setitem(
        sys.modules,
        "custom_components.bticino_c300x.debug_ws",
        debug_ws,
    )
    monkeypatch.setitem(sys.modules, "custom_components.bticino_c300x.camera", camera)
    monkeypatch.setitem(sys.modules, ring_preview_ws.__name__, ring_preview_ws)
    hass = SimpleNamespace(data={})

    assert asyncio.run(integration.async_setup(hass, {})) is True

    assert hass.data[DOMAIN] == {}
    assert calls == ["blueprints", "frontend", "services", "debug-ws", "ws", "ring-preview-ws"]


@pytest.mark.parametrize(
    "marker",
    [
        "agent_update_payload_pending",
        "agent_update_qml_pending",
        # Reported state only, written once by the startup sync.
        "homeassistant_media_user_bootstrapped",
        # Written when the Lovelace card hint is opened or dismissed.
        "frontend_card_setup_dismissed",
        "frontend_card_setup_repair_version",
        # Removed once a new entry applied its Display setting.
        "display_setting_pending",
        # The PCMU switch a new installation owes its first start.
        "install_pcmu_pending",
        # The model the agent named last; a loaded entry reads its agent.
        "station_model",
    ],
)
def test_payload_recovery_marker_does_not_reload_active_update(marker) -> None:
    from custom_components.bticino_c300x.runtime_manager import _entry_update_listener

    calls: list[str] = []

    async def reload(entry_id: str) -> None:
        calls.append(entry_id)

    hass = types.SimpleNamespace(config_entries=types.SimpleNamespace(async_reload=reload))
    entry = types.SimpleNamespace(entry_id="entry-1", data={"agent_host": "test"}, options={})
    listener = _entry_update_listener(entry)
    entry.data[marker] = True
    asyncio.run(listener(hass, entry))
    entry.data.pop(marker)
    asyncio.run(listener(hass, entry))
    assert calls == []
    entry.options["video_enabled"] = True
    asyncio.run(listener(hass, entry))
    assert calls == ["entry-1"]


def test_setup_entry_builds_runtime_and_forwards_platforms(
    monkeypatch: pytest.MonkeyPatch,
    snapshot_runtime_boundary,
) -> None:
    calls: list[str] = []
    from homeassistant.helpers import aiohttp_client, dispatcher, entity_registry

    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda _hass: "session")
    monkeypatch.setattr(entity_registry, "async_get", lambda _hass: SimpleNamespace(async_get_entity_id=lambda *_: None))
    signals = []
    monkeypatch.setattr(
        dispatcher, "async_dispatcher_send", lambda *args: signals.append(args)
    )
    import custom_components.bticino_c300x.call_sync as call_sync

    call_signals = []
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: call_signals.append(args[1:]))

    import custom_components.bticino_c300x.agent_update as agent_update
    import custom_components.bticino_c300x.capabilities as capabilities
    import custom_components.bticino_c300x.events as events
    import custom_components.bticino_c300x.inventory_devices as inventory_devices
    import custom_components.bticino_c300x.media as media
    import custom_components.bticino_c300x.repair_issues as repair_issues
    import custom_components.bticino_c300x.services as services
    import custom_components.bticino_c300x.webhook as webhook

    monkeypatch.setattr(agent_update, "async_load_packaged_bundle_metadata", _async_empty)
    monkeypatch.setattr(inventory_devices, "async_register_inventory_devices", _async_empty)
    monkeypatch.setattr(
        agent_update,
        "compare_agent_bundle",
        lambda _setup, _bundle, **_kwargs: {"available": False},
    )
    monkeypatch.setattr(
        capabilities,
        "gate_capabilities",
        lambda caps, *, doorbell_video_enabled, c100x=False: caps,
    )
    monkeypatch.setattr(
        events,
        "async_start_agent_event_registration",
        lambda *_args, **_kwargs: _async_value(lambda: calls.append("event-registration")),
    )
    monkeypatch.setattr(media, "async_setup_media_view", lambda _hass: calls.append("media-view"))
    monkeypatch.setattr(
        repair_issues,
        "async_sync_entry_repair_issues",
        lambda _hass, _entry: calls.append("repair-sync"),
    )
    monkeypatch.setattr(
        services,
        "async_setup_services",
        lambda _hass: _async_value(calls.append("services")),
    )
    monkeypatch.setattr(
        webhook,
        "async_register_webhook",
        lambda _hass, _entry: lambda: calls.append("webhook-unregister"),
    )
    monkeypatch.setattr(
        webhook,
        "async_register_agent_event_webhook",
        lambda *_args: lambda: calls.append("event-webhook-unregister"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_configure_device_activations",
        _record_async(calls, "activations"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_configure_display_bridge",
        _record_async(calls, "display"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_sync_device_ui_patch",
        _record_async(calls, "qml"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_sync_device_user",
        _record_async(calls, "user"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_track_display_bridge_updates",
        lambda _hass, _entry: lambda: calls.append("display-unregister"),
    )
    monkeypatch.setattr(
        runtime_manager,
        "_async_remove_stale_gui_dependent_entities",
        lambda _hass, _entry: calls.append("remove-stale"),
    )
    monkeypatch.setattr(runtime_manager, "C300XAgentApi", _SetupApi)

    entry = _entry(
        data={
            CONF_AGENT_HOST: "192.0.2.60",
            CONF_AGENT_TOKEN: "agent-token",
            CONF_MAINTENANCE_TOKEN: "maintenance-token",
            CONF_WEBHOOK_ID: "webhook-id",
            CONF_SHARED_SECRET: "secret",
            CONF_EVENT_WEBHOOK_ID: "event-webhook-id",
            CONF_EVENT_WEBHOOK_TOKEN: "event-token",
            **_STATION,
        },
        options={CONF_VIDEO_ENABLED: True},
    )
    entry.added_listeners = []
    entry.async_on_unload = lambda callback: entry.added_listeners.append(callback)
    entry.add_update_listener = lambda callback: ("listener", callback)
    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(
            async_forward_entry_setups=lambda _entry, platforms: _async_value(
                calls.append(f"forward:{','.join(platforms)}")
            )
        ),
    )

    async def setup():
        assert await integration.async_setup_entry(hass, entry) is True
        task = entry.runtime_data.resources.startup_sync_task
        assert task is not None
        await task

    asyncio.run(setup())
    snapshot_runtime_boundary.assert_awaited_once_with(hass, entry)
    assert len(signals) == 1
    # The units and calls are read before the platforms load.
    assert call_signals == [(call_sync.SIGNAL_CALLS_CHANGED, "entry-1")]

    assert entry.runtime_data.agent_info["version"] == "1.2.0"
    assert runtime_manager.CAMERA_PLATFORM in entry.runtime_data.loaded_platforms
    assert entry.runtime_data.agent_update_state == {"available": False}
    assert calls == [
        "repair-sync",
        "qml",
        "services",
        # After "qml": the cleanup asks whether the Display patch is active, and
        # that status is only loaded by the platform-gate step.
        "remove-stale",
        "activations",
        "media-view",
        "forward:binary_sensor,button,event,number,sensor,select,switch,camera",
        # No explicit UI option or confirmed legacy patch: preserve the bridge.
        "user",
        "repair-sync",
    ]
    assert entry.added_listeners


def test_setup_entry_rejects_missing_required_fields() -> None:
    hass = SimpleNamespace(data={})
    entry = _entry(data={})

    assert asyncio.run(integration.async_setup_entry(hass, entry)) is False


@pytest.mark.parametrize("stage", ["event-webhook", "event-registration", "services", "platforms"])
@pytest.mark.parametrize("cancelled", [False, True])
@pytest.mark.parametrize("cleanup_error", [False, True])
def test_setup_failure_releases_callbacks_and_allows_retry(
    monkeypatch, stage, cancelled, cleanup_error, snapshot_runtime_boundary
):
    from custom_components.bticino_c300x import events, repair_issues, services, webhook

    active = set()
    fail = True
    original_error = asyncio.CancelledError() if cancelled else RuntimeError("setup failed")

    def checkpoint(name):
        if fail and stage == name:
            raise original_error

    def register(name):
        checkpoint(name)
        assert name not in active
        active.add(name)

        def release():
            active.remove(name)
            if fail and cleanup_error and name == "event-webhook":
                raise RuntimeError("cleanup failed")

        return release

    async def register_events(*args, **kwargs):
        return register("event-registration")

    async def service_setup(hass):
        checkpoint("services")

    async def platforms(self):
        checkpoint("platforms")

    async def noop(*args):
        pass

    monkeypatch.setattr(webhook, "async_register_webhook", lambda *args: register("webhook"))
    monkeypatch.setattr(webhook, "async_register_agent_event_webhook", lambda *args: register("event-webhook"))
    monkeypatch.setattr(events, "async_start_agent_event_registration", register_events)
    monkeypatch.setattr(services, "async_setup_services", service_setup)
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", lambda *args: None)
    monkeypatch.setattr(runtime_manager, "_async_remove_stale_gui_dependent_entities", lambda *args: None)
    manager_type = runtime_manager.C300XRuntimeManager
    monkeypatch.setattr(manager_type, "_required_config_present", lambda self: True)
    monkeypatch.setattr(manager_type, "_build_agent_api", lambda self: object())
    monkeypatch.setattr(manager_type, "async_sync_calls", noop)
    monkeypatch.setattr(manager_type, "async_validate_agent", noop)
    monkeypatch.setattr(manager_type, "async_sync_platform_gate_state", noop)
    monkeypatch.setattr(manager_type, "async_sync_activation_state", noop)
    monkeypatch.setattr(manager_type, "async_forward_platforms", platforms)
    monkeypatch.setattr(manager_type, "async_schedule_startup_sync", lambda self: None)
    entry = _entry(data=dict(_STATION))
    entry.add_update_listener = lambda callback: lambda: None
    entry.async_on_unload = lambda callback: None
    hass = SimpleNamespace(data={})

    async def exercise():
        with pytest.raises(type(original_error)) as caught:
            await manager_type(hass, entry).async_prepare()
        assert caught.value is original_error
        assert not active
        assert entry.entry_id not in hass.data[DOMAIN].get(DATA_RUNTIME_ENTRIES, {})

        nonlocal fail
        fail = False
        assert await manager_type(hass, entry).async_prepare()
        assert active == {"webhook", "event-webhook", "event-registration"}
        runtime_manager.cleanup_entry_runtime_resources(hass, entry)
        assert not active

    asyncio.run(exercise())


@pytest.mark.parametrize("migrated", [False, True])
def test_an_entry_builds_entities_only_with_the_station_id(
    monkeypatch, migrated, caplog, snapshot_runtime_boundary,
):
    """An entry from before 3.1.0 that could not migrate yet (station offline,
    outdated agent) loads no platform: the entry id never stands in."""
    from custom_components.bticino_c300x import events, repair_issues, services, webhook

    forwarded = []

    async def noop(*args, **kwargs):
        return None

    async def platforms(self):
        forwarded.append(self.entry.entry_id)

    async def sync_calls(self):
        if migrated:
            # The migration stores the station id before the platforms load.
            self.entry.data = {**self.entry.data, **_STATION}

    monkeypatch.setattr(webhook, "async_register_webhook", lambda *args: lambda: None)
    monkeypatch.setattr(webhook, "async_register_agent_event_webhook", lambda *args: lambda: None)
    monkeypatch.setattr(events, "async_start_agent_event_registration", lambda *a, **k: _async_value(lambda: None))
    monkeypatch.setattr(services, "async_setup_services", noop)
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", lambda *args: None)
    monkeypatch.setattr(runtime_manager, "_async_remove_stale_gui_dependent_entities", lambda *args: None)
    manager_type = runtime_manager.C300XRuntimeManager
    monkeypatch.setattr(manager_type, "_required_config_present", lambda self: True)
    monkeypatch.setattr(manager_type, "_build_agent_api", lambda self: object())
    monkeypatch.setattr(manager_type, "async_sync_calls", sync_calls)
    monkeypatch.setattr(manager_type, "async_validate_agent", noop)
    monkeypatch.setattr(manager_type, "async_sync_platform_gate_state", noop)
    monkeypatch.setattr(manager_type, "async_sync_activation_state", noop)
    monkeypatch.setattr(manager_type, "async_forward_platforms", platforms)
    monkeypatch.setattr(manager_type, "async_schedule_startup_sync", lambda self: None)
    entry = _entry(data={}, options={CONF_DEVICE_UI_ENABLED: False})
    entry.add_update_listener = lambda callback: lambda: None
    entry.async_on_unload = lambda callback: None
    hass = SimpleNamespace(data={})

    assert asyncio.run(manager_type(hass, entry).async_prepare())
    if migrated:
        assert forwarded == ["entry-1"]
        assert entry.runtime_data.loaded_platforms
    else:
        assert forwarded == []
        assert entry.runtime_data.loaded_platforms == ()
        assert "waits for the station's outdoor units" in caplog.text
    runtime_manager.cleanup_entry_runtime_resources(hass, entry)


def test_remove_entry_clears_repair_issues_and_runtime_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    import custom_components.bticino_c300x.notify_names as notify_names
    import custom_components.bticino_c300x.repair_issues as repair_issues
    import custom_components.bticino_c300x.visitor_journal as visitor_journal

    remove_journal = AsyncMock()
    monkeypatch.setattr(visitor_journal, "async_remove_journal", remove_journal)

    remove_name = AsyncMock()
    monkeypatch.setattr(notify_names, "async_remove_name", remove_name)
    remove_index = AsyncMock()
    monkeypatch.setattr("custom_components.bticino_c300x.scoped_media_index.async_remove_scoped_index", remove_index)
    cleared: list[str] = []
    cancelled: list[str] = []
    callbacks: list[str] = []
    monkeypatch.setattr(
        repair_issues,
        "async_clear_entry_repair_issues",
        lambda _hass, entry_id: cleared.append(entry_id),
    )
    entry = _entry(data={})
    entry.runtime_data = SimpleNamespace(
        system_metrics_cache=SimpleNamespace(
            cancel=lambda: cancelled.append("metrics")
        ),
        connection_state=SimpleNamespace(
            expire_unavailable=lambda: callbacks.append("expire")
        ),
        resources=C300XRuntimeResources(
            unregister_event_registration=lambda: callbacks.append("registration"),
            unregister_display_bridge_updates=lambda: callbacks.append("display"),
            unregister_event_webhook=lambda: callbacks.append("event-webhook"),
            unregister_webhook=lambda: callbacks.append("webhook"),
            memos_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("memos")
            ),
            answering_machine_messages_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("messages")
            ),
        ),
    )
    entry_locks.entry_lock(entry.entry_id, "ring_capture")
    hass = SimpleNamespace(
        data={DOMAIN: {DATA_RUNTIME_ENTRIES: {entry.entry_id: entry.runtime_data}}}
    )

    asyncio.run(integration.async_remove_entry(hass, entry))
    remove_journal.assert_awaited_once_with(hass, entry.entry_id)
    remove_index.assert_awaited_once_with(hass, entry.entry_id)

    remove_name.assert_awaited_once_with(hass, entry.entry_id)
    assert cleared == [entry.entry_id]
    assert callbacks == [
        "expire",
        "registration",
        "display",
        "event-webhook",
        "webhook",
    ]
    assert cancelled == ["metrics", "memos", "messages"]
    assert entry.runtime_data.resources.memos_refresh_task is None
    assert entry.runtime_data.resources.answering_machine_messages_refresh_task is None
    assert not any(key[0] == entry.entry_id for key in entry_locks._locks)
    assert hass.data[DOMAIN][DATA_RUNTIME_ENTRIES] == {}


def test_setup_recovery_retries_until_agent_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduled: list[Any] = []
    cancelled: list[int] = []
    sent: list[str] = []
    reloaded: list[str] = []

    import homeassistant.helpers.dispatcher as dispatcher
    import homeassistant.helpers.event as event_helper

    def call_later(_hass: Any, _delay: int, callback: Any) -> Any:
        scheduled.append(callback)
        return lambda: cancelled.append(len(scheduled))

    monkeypatch.setattr(event_helper, "async_call_later", call_later, raising=False)
    monkeypatch.setattr(
        dispatcher,
        "async_dispatcher_send",
        lambda _hass, _signal, entry_id: sent.append(entry_id),
        raising=False,
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_reload=lambda entry_id: _async_value(reloaded.append(entry_id))
        )
    )
    entry = _entry()
    connection_state = C300XConnectionState()
    api = _RecoveringSetupApi()

    cancel = runtime_manager._async_start_setup_recovery(hass, entry, api, connection_state)
    asyncio.run(scheduled[0]())
    asyncio.run(scheduled[1]())
    cancel()

    assert sent == ["entry-1"]
    assert reloaded == ["entry-1"]
    assert cancelled == []


@pytest.mark.parametrize("result", ["success", "failure", "cancelled"])
def test_setup_recovery_cancel_stops_inflight_probe(
    monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    scheduled = []
    sent = []
    reloaded = []
    import homeassistant.helpers.dispatcher as dispatcher
    import homeassistant.helpers.event as event_helper

    def call_later(_hass, _delay, callback):
        scheduled.append(callback)
        return lambda: None

    monkeypatch.setattr(event_helper, "async_call_later", call_later)
    monkeypatch.setattr(dispatcher, "async_dispatcher_send", lambda *args: sent.append(args))

    async def run():
        started = asyncio.Event()
        finish = asyncio.Event()
        interrupted = []

        async def validate():
            started.set()
            try:
                await finish.wait()
            except asyncio.CancelledError:
                interrupted.append(True)
                if result == "cancelled":
                    raise
            if result == "failure":
                raise api_errors.C300XAgentApiError("offline")
            return {}

        async def reload(entry_id):
            reloaded.append(entry_id)

        hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=reload))
        cancel = runtime_manager._async_start_setup_recovery(
            hass, _entry(), SimpleNamespace(async_validate_setup=validate), C300XConnectionState()
        )
        task = asyncio.create_task(scheduled[0]())
        await started.wait()
        cancel()
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
        assert interrupted == [True]
        assert reloaded == []
        assert sent == []
        assert len(scheduled) == 1

    asyncio.run(run())


def test_setup_recovery_does_not_cancel_its_own_successful_reload(monkeypatch):
    scheduled = []
    reloaded = []
    import homeassistant.helpers.event as event_helper

    def call_later(_hass, _delay, callback):
        scheduled.append(callback)
        return lambda: None

    monkeypatch.setattr(event_helper, "async_call_later", call_later)

    async def run():
        async def reload(entry_id):
            cancel()
            await asyncio.sleep(0)
            reloaded.append(entry_id)

        hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=reload))
        cancel = runtime_manager._async_start_setup_recovery(
            hass, _entry(), SimpleNamespace(async_validate_setup=lambda: _async_value({})),
            C300XConnectionState(),
        )
        await scheduled[0]()
        assert reloaded == ["entry-1"]

    asyncio.run(run())


def test_setup_helpers_keep_existing_secrets_and_select_platforms() -> None:
    data = {CONF_WEBHOOK_ID: "existing", CONF_SHARED_SECRET: object()}

    integration._ensure_generated_setup_secret(data, CONF_WEBHOOK_ID, 24)
    integration._ensure_generated_setup_secret(data, CONF_SHARED_SECRET, 32)

    assert data[CONF_WEBHOOK_ID] == "existing"
    assert not isinstance(data[CONF_SHARED_SECRET], str)
    video_entry = _entry(options={CONF_VIDEO_ENABLED: True})
    no_video_entry = _entry(options={CONF_VIDEO_ENABLED: False})
    capabilities = {"doorbell_video": {"supported": True}}
    assert runtime_manager.CAMERA_PLATFORM in runtime_manager._entry_platforms(
        video_entry, capabilities
    )
    assert runtime_manager.CAMERA_PLATFORM not in runtime_manager._entry_platforms(
        no_video_entry, capabilities
    )
    assert runtime_manager._offline_setup_data(RuntimeError("offline"))["offline_error"]


def test_device_user_and_activation_config_helpers() -> None:
    entry = _entry(
        options={
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
        }
    )

    # Manual sets the stair light's address; the station's items are read all the same.
    assert runtime_manager._entry_activation_config(entry) == (
        True,
        True,
        [
            {
                "address": "10",
                "addressMode": "manual",
                "id": "stair_light",
                "name": "Stair light",
                "type": "stair_light",
            }
        ],
    )


def test_configure_device_activations_updates_only_when_needed() -> None:
    entry = _activation_entry(
        options={
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "07",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "07",
        }
    )
    api = _ActivationApi(
        {
            "activations_enabled": True,
            "activations_auto_discover": True,
        }
    )

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    assert api.configured == [
        (
            True,
            True,
            [
                {
                    "address": "77",
                    "addressMode": "manual",
                    "id": "stair_light",
                    "name": "Stair light",
                    "type": "stair_light",
                }
            ],
        )
    ]


def test_entry_activation_config_includes_additional_activation_items() -> None:
    entry = _activation_entry(
        options={
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "07",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "07",
            CONF_DEVICE_ACTIVATIONS: [
                {
                    "id": "front_lock",
                    "name": "Front lock",
                    "type": "lock",
                    "address": "10",
                }
            ],
        }
    )

    assert runtime_manager._entry_activation_config(entry) == (
        True,
        True,
        [
            {
                "address": "77",
                "addressMode": "manual",
                "id": "stair_light",
                "name": "Stair light",
                "type": "stair_light",
            },
            {
                "address": "10",
                "addressMode": "manual",
                "id": "front_lock",
                "name": "Front lock",
                "type": "lock",
            },
        ],
    )


_MANUAL_STAIR_LIGHT_21 = {
    "address": "21",
    "addressMode": "manual",
    "id": "stair_light",
    "name": "Stair light",
    "type": "stair_light",
}


def test_an_existing_manual_entry_reads_the_station_s_items_after_its_next_sync() -> None:
    """Manual sets only the stair light's address; before 3.1 it switched the station's items off."""

    entry = _activation_entry(
        options={
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "02",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "01",
        }
    )
    api = _ActivationApi(
        {
            "activations_enabled": True,
            "activations_auto_discover": False,
        },
        items=[_MANUAL_STAIR_LIGHT_21],
    )

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    # The same configured items; only the station's are switched on again.
    assert api.configured == [(True, True, [_MANUAL_STAIR_LIGHT_21])]
    api.configured.clear()
    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))
    assert api.configured == []


@pytest.mark.parametrize("mode", [DEVICE_ACTIVATION_MODE_AUTO, DEVICE_ACTIVATION_MODE_MANUAL])
def test_configure_device_activations_leaves_an_agent_that_matches(mode: str) -> None:
    entry = _activation_entry(
        options={
            CONF_DEVICE_ACTIVATION_MODE: mode,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "02",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "01",
        }
    )
    manual = mode == DEVICE_ACTIVATION_MODE_MANUAL
    api = _ActivationApi(
        {
            "activations_enabled": True,
            "activations_auto_discover": True,
            "stair_light_default_address": "21" if manual else "",
        },
        items=[_MANUAL_STAIR_LIGHT_21] if manual else [],
    )

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    assert api.configured == []


@pytest.mark.parametrize(("options", "address", "switched"), [
    ({CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO}, "", "11"),
    ({CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
      CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "03", CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "04"}, "34", "34"),
])
def test_the_agent_s_stair_light_address_follows_the_entry(
    options: dict[str, Any], address: str, switched: str,
) -> None:
    """Installed in Manual at 21, then saved as Automatic or at another address: no reinstall."""

    entry = _activation_entry(options=options)
    entry.runtime_data.capabilities["stair_light"]["default_address"] = "21"
    items = [] if address == "" else [{**_MANUAL_STAIR_LIGHT_21, "address": address}]
    api = _ActivationApi(
        {"activations_enabled": True, "activations_auto_discover": True, "stair_light_default_address": "21"},
        items=items,
    )

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    assert api.stair_light_addresses == [address]
    # The capabilities were read before the sync; the button follows the new address.
    assert entry.runtime_data.capabilities["stair_light"]["default_address"] == switched
    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))
    assert api.stair_light_addresses == [address]


def test_configure_device_activations_keeps_automatic_as_it_was() -> None:
    """Automatic reads the station's items and sends no stair-light item of its own."""

    entry = _activation_entry(options={CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO})
    api = _ActivationApi(
        {
            "activations_enabled": True,
            "activations_auto_discover": False,
        },
        items=[_MANUAL_STAIR_LIGHT_21],
    )

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    assert api.configured == [(True, True, [])]


def test_configure_device_activations_ignores_agent_errors() -> None:
    entry = _activation_entry(
        options={
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "07",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "07",
        }
    )
    api = _ActivationApi({}, error=api_errors.C300XAgentApiError)

    asyncio.run(runtime_manager._async_configure_device_activations(entry, api))

    assert api.configured == []


def test_configure_display_bridge_registers_and_clears_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import custom_components.bticino_c300x.callback_url as callback_url

    async def generate_callback_url(_hass: Any, _entry: Any, webhook_id: str) -> str:
        return f"https://ha.local/{webhook_id}"

    monkeypatch.setattr(callback_url, "async_generate_agent_callback_url", generate_callback_url)
    entry = _entry(
        data={
            CONF_WEBHOOK_ID: "webhook-id",
            CONF_SHARED_SECRET: "secret",
        },
        options={CONF_DEVICE_UI_ENABLED: True},
    )
    entry.runtime_data = SimpleNamespace(
        diagnostics=C300XRuntimeDiagnostics(
            display_bridge_diagnostics=C300XCallbackDiagnostics()
        )
    )
    api = _DisplayBridgeApi({"configured": False})

    asyncio.run(runtime_manager._async_configure_display_bridge("hass", entry, api))

    assert api.configured == [(True, "https://ha.local/webhook-id", "secret")]
    assert api.notifications == ["display_bridge.state"]
    assert entry.runtime_data.diagnostics.display_bridge_diagnostics.last_error is None

    entry.options[CONF_DEVICE_UI_ENABLED] = False
    api = _DisplayBridgeApi({"configured": True})
    asyncio.run(runtime_manager._async_configure_display_bridge("hass", entry, api))
    assert api.configured == [(False, "", "")]
    assert api.notifications == []


def test_configure_display_bridge_skips_matching_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import custom_components.bticino_c300x.callback_url as callback_url
    from custom_components.bticino_c300x.api import (
        display_bridge_callback_fingerprint,
    )

    async def generate_callback_url(_hass: Any, _entry: Any, webhook_id: str) -> str:
        return f"https://ha.local/{webhook_id}"

    monkeypatch.setattr(callback_url, "async_generate_agent_callback_url", generate_callback_url)
    entry = _entry(
        data={
            CONF_WEBHOOK_ID: "webhook-id",
            CONF_SHARED_SECRET: "secret",
        },
        options={CONF_DEVICE_UI_ENABLED: True},
    )
    expected_hash = display_bridge_callback_fingerprint(
        True,
        "https://ha.local/webhook-id",
        "secret",
    )
    entry.runtime_data = SimpleNamespace(
        diagnostics=C300XRuntimeDiagnostics(
            display_bridge_diagnostics=C300XCallbackDiagnostics()
        )
    )
    api = _DisplayBridgeApi(
        {"configured": True, "callback_hash": expected_hash}
    )

    asyncio.run(runtime_manager._async_configure_display_bridge("hass", entry, api))

    assert api.configured == []
    assert api.notifications == ["display_bridge.state"]
    assert entry.runtime_data.diagnostics.display_bridge_diagnostics.last_error is None


def test_unsupported_display_configuration_event_is_nonfatal() -> None:
    class Api:
        async def async_notify_display_bridge_event(self, topic, *, unread):
            assert topic == "display_bridge.state"
            assert unread is False
            raise api_errors.C300XAgentApiUnsupportedError("unsupported")

    entry = _entry()
    entry.runtime_data = SimpleNamespace()
    asyncio.run(runtime_manager._async_notify_display_configuration(entry, Api()))


def test_configure_display_bridge_records_agent_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import custom_components.bticino_c300x.callback_url as callback_url

    async def generate_callback_url(_hass: Any, _entry: Any, webhook_id: str) -> str:
        return f"https://ha.local/{webhook_id}"

    monkeypatch.setattr(callback_url, "async_generate_agent_callback_url", generate_callback_url)
    for error in (
        api_errors.C300XAgentApiUnsupportedError("unsupported"),
        api_errors.C300XAgentApiError("failed"),
    ):
        entry = _entry(
            data={
                CONF_WEBHOOK_ID: "webhook-id",
                CONF_SHARED_SECRET: "secret",
            },
            options={CONF_DEVICE_UI_ENABLED: True},
        )
        entry.runtime_data = SimpleNamespace(
            diagnostics=C300XRuntimeDiagnostics(
                display_bridge_diagnostics=C300XCallbackDiagnostics()
            )
        )
        api = _DisplayBridgeApi({}, error=error)

        asyncio.run(runtime_manager._async_configure_display_bridge("hass", entry, api))

        assert api.configured == []
        assert (
            entry.runtime_data.diagnostics.display_bridge_diagnostics.last_error
            is not None
        )


def test_sync_device_user_bootstraps_missing_media_user_once() -> None:
    entry = _entry(
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        }
    )
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi({"homeassistant_user_present": False}),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.api.ensure_labels == ["Home Assistant HA Test"]
    assert entry.runtime_data.device_user_status == {
        "homeassistant_user_present": True,
        "media_identity_available": True,
        "routes_consistent": True,
        "device_routing_applied": True,
        "media_user_label_applied": True,
    }
    assert entry.runtime_data.device_user_status_updated_at is not None
    assert updates == [
        {"data": {CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED: True}}
    ]


def test_sync_device_user_recreates_a_media_user_lost_after_bootstrap() -> None:
    """A device can lose the user again -- firmware update, factory reset,
    overwritten route files. Treating the first success as final left those
    installs with a repair hint that nothing could clear."""

    entry = _entry(
        data={CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED: True},
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        },
    )
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi({"homeassistant_user_present": False}),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.api.ensure_labels == ["Home Assistant HA Test"]
    assert entry.runtime_data.device_user_status["homeassistant_user_present"] is True
    # Already recorded, so nothing to persist again.
    assert updates == []


def test_sync_device_user_leaves_a_healthy_device_alone() -> None:
    """The agent status is the gate, so a device that is already set up is
    never written to -- however often setup runs."""

    entry = _entry(
        data={CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED: True},
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        },
    )
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi(
            {
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": True,
            }
        ),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.api.ensure_labels == []
    assert updates == []


def test_sync_device_user_respects_the_disabled_create_option() -> None:
    """Opting out still means opting out, even when the device is missing it."""

    entry = _entry(
        data={CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED: True},
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: False,
        },
    )
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi({"homeassistant_user_present": False}),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.api.ensure_labels == []
    assert updates == []


def test_sync_device_user_does_not_mark_failed_bootstrap() -> None:
    entry = _entry(
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        }
    )
    api = _DeviceUserApi({"homeassistant_user_present": False})
    api._ensure_status = {
        "homeassistant_user_present": False,
        "media_identity_available": False,
        "routes_consistent": False,
    }
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=api,
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert api.ensure_labels == ["Home Assistant HA Test"]
    assert entry.runtime_data.device_user_status == api._ensure_status
    assert updates == []


def test_sync_device_user_skips_when_disabled_or_unsupported() -> None:
    for entry in (
        _entry(options={CONF_VIDEO_ENABLED: False}),
        _entry(options={CONF_VIDEO_ENABLED: True}),
    ):
        entry.runtime_data = SimpleNamespace(
            capabilities={}
            if entry.options.get(CONF_VIDEO_ENABLED)
            else {"device_user": {"supported": True}},
            api=_DeviceUserApi({"homeassistant_user_present": False}),
            device_user_status={},
            device_user_status_updated_at=None,
        )
        hass, updates = _hass_with_config_updates()

        asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

        assert entry.runtime_data.api.ensure_labels == []
        assert entry.runtime_data.device_user_status == {}
        assert updates == []


def test_sync_device_user_refreshes_existing_status_without_repair() -> None:
    entry = _entry(
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        }
    )
    status = {
        "homeassistant_user_present": True,
        "media_identity_available": True,
        "routes_consistent": True,
        "device_routing_applied": True,
        "media_user_label_applied": True,
    }
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi(status),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.api.ensure_labels == []
    assert entry.runtime_data.device_user_status == status
    assert entry.runtime_data.device_user_status_updated_at is not None
    assert updates == [
        {"data": {CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED: True}}
    ]


def test_sync_device_user_ignores_agent_failures() -> None:
    for error in (
        api_errors.C300XAgentApiUnsupportedError("unsupported"),
        api_errors.C300XAgentApiError("failed"),
    ):
        entry = _entry(
            options={
                CONF_VIDEO_ENABLED: True,
                CONF_CREATE_HOMEASSISTANT_USER: True,
            }
        )
        entry.runtime_data = SimpleNamespace(
            capabilities={"device_user": {"supported": True}},
            api=_DeviceUserApi({"homeassistant_user_present": False}, error=error),
            device_user_status={},
            device_user_status_updated_at=None,
        )
        hass, updates = _hass_with_config_updates()

        asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

        assert entry.runtime_data.device_user_status == {}
        assert updates == []


def test_sync_device_user_does_not_repair_unavailable_status() -> None:
    entry = _entry(
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        }
    )
    status = {
        "available": False,
        "supported": True,
        "homeassistant_user_present": None,
        "routes_consistent": None,
        "device_routing_applied": None,
        "media_user_label_applied": None,
        "error": "status_failed",
    }
    entry.runtime_data = SimpleNamespace(
        capabilities={"device_user": {"supported": True}},
        api=_DeviceUserApi(status),
        device_user_status={},
        device_user_status_updated_at=None,
    )
    hass, updates = _hass_with_config_updates()

    asyncio.run(runtime_manager._async_sync_device_user(hass, entry))

    assert entry.runtime_data.device_user_status == status
    assert entry.runtime_data.api.ensure_labels == []
    assert updates == []


def test_refresh_self_test_updates_or_clears_status() -> None:
    async def _run() -> None:
        entry = _entry()
        entry.runtime_data = SimpleNamespace(
            api=_SelfTestApi({"ok": True, "checks": {"firewall": {"ok": True}}}),
            self_test_status={},
            self_test_status_updated_at=None,
        )

        await runtime_manager._async_refresh_self_test(entry)

        assert entry.runtime_data.self_test_status == {
            "ok": True,
            "checks": {"firewall": {"ok": True}},
        }
        assert entry.runtime_data.self_test_status_updated_at is not None

        entry.runtime_data.api = _SelfTestApi(
            {},
            error=api_errors.C300XAgentApiUnsupportedError("unsupported"),
        )
        await runtime_manager._async_refresh_self_test(entry)

        assert entry.runtime_data.self_test_status == {}
        assert entry.runtime_data.self_test_status_updated_at is None

        entry.runtime_data.api = _SelfTestApi(
            {},
            error=api_errors.C300XAgentApiError("failed"),
        )
        await runtime_manager._async_refresh_self_test(entry)

        assert entry.runtime_data.self_test_status == {}
        assert entry.runtime_data.self_test_status_updated_at is None

    asyncio.run(_run())


def test_sync_device_ui_patch_refreshes_status(monkeypatch: pytest.MonkeyPatch) -> None:
    import custom_components.bticino_c300x.qml_patch as qml_patch

    async def refresh_qml_patch_status(_entry: Any) -> dict[str, bool]:
        return {"applied": True}

    monkeypatch.setattr(qml_patch, "async_refresh_qml_patch_status", refresh_qml_patch_status)
    entry = _entry()
    entry.runtime_data = SimpleNamespace(
        capabilities={"maintenance": {"supported": True, "qml_status": True}},
        qml_patch_status={},
        diagnostics=C300XRuntimeDiagnostics(
            qml_patch_diagnostics=C300XOperationDiagnostics()
        ),
    )

    asyncio.run(runtime_manager._async_sync_device_ui_patch(entry))

    assert entry.runtime_data.qml_patch_status == {"applied": True}
    assert entry.runtime_data.diagnostics.qml_patch_diagnostics.last_error is None


def test_sync_device_ui_patch_skips_unsupported_or_failed_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import custom_components.bticino_c300x.qml_patch as qml_patch

    async def refresh_qml_patch_status(_entry: Any) -> dict[str, bool]:
        raise api_errors.C300XAgentApiError("failed")

    monkeypatch.setattr(qml_patch, "async_refresh_qml_patch_status", refresh_qml_patch_status)

    unsupported_entry = _entry()
    unsupported_entry.runtime_data = SimpleNamespace(
        capabilities={},
        qml_patch_status={"old": True},
        diagnostics=C300XRuntimeDiagnostics(
            qml_patch_diagnostics=C300XOperationDiagnostics()
        ),
    )
    asyncio.run(runtime_manager._async_sync_device_ui_patch(unsupported_entry))
    assert unsupported_entry.runtime_data.qml_patch_status == {}

    failed_entry = _entry()
    failed_entry.runtime_data = SimpleNamespace(
        capabilities={"maintenance": {"supported": True, "qml_status": True}},
        qml_patch_status={"old": True},
        diagnostics=C300XRuntimeDiagnostics(
            qml_patch_diagnostics=C300XOperationDiagnostics()
        ),
    )
    asyncio.run(runtime_manager._async_sync_device_ui_patch(failed_entry))
    assert failed_entry.runtime_data.qml_patch_status == {"old": True}
    assert (
        failed_entry.runtime_data.diagnostics.qml_patch_diagnostics.last_error
        == "C300XAgentApiError: failed"
    )


def test_display_bridge_tracking_and_notify_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    dispatch_unsubs: list[str] = []
    state_unsubs: list[str] = []
    dispatcher_callbacks: list[Any] = []
    state_callbacks: list[Any] = []
    listened_events: list[str] = []

    monkeypatch.setattr(
        runtime_manager,
        "_async_schedule_display_bridge_notify",
        lambda *_args: calls.append("notify"),
    )

    import homeassistant.helpers.dispatcher as dispatcher

    class FakeBus:
        def async_listen(self, event_type: str, callback: Any) -> Any:
            listened_events.append(event_type)
            state_callbacks.append(callback)
            return lambda: state_unsubs.append("state")

    def connect_dispatcher(_hass: Any, _signal: str, callback: Any) -> Any:
        dispatcher_callbacks.append(callback)
        return lambda: dispatch_unsubs.append("dispatch")

    monkeypatch.setattr(
        dispatcher,
        "async_dispatcher_connect",
        connect_dispatcher,
        raising=False,
    )

    entry = _entry(
        options={
            CONF_DEVICE_UI_ENABLED: True,
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        }
    )
    hass = SimpleNamespace(
        data={
            "alarmo": {
                "sensor_handler": SimpleNamespace(
                    _config={
                        "binary_sensor.front_door": {"type": "door"},
                        "binary_sensor.window": {"type": "window"},
                    }
                )
            }
        },
        bus=FakeBus(),
    )
    unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)

    assert callable(unsubscribe)
    assert listened_events == ["state_changed"]
    assert calls == []

    state_callbacks[0](SimpleNamespace(data={"entity_id": "sensor.temperature"}))
    assert calls == []

    state_callbacks[0](SimpleNamespace(data={"entity_id": "binary_sensor.unlisted"}))
    assert calls == []

    state_callbacks[0](SimpleNamespace(data={"entity_id": "binary_sensor.front_door"}))
    assert calls == ["notify"]

    state_callbacks[0](
        SimpleNamespace(data={"entity_id": "alarm_control_panel.home"})
    )
    assert calls == ["notify", "notify"]

    dispatcher_callbacks[0]()
    assert calls == ["notify", "notify", "notify"]
    unsubscribe()
    assert state_unsubs == ["state"]
    assert dispatch_unsubs == ["dispatch"]

    entry.options["alarm_page_entity_id"] = "switch.porch"
    unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)
    before = len(calls)
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "switch.porch"}))
    assert len(calls) == before + 1
    dispatcher_callbacks[-1]()
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "switch.porch"}))
    assert len(calls) == before + 3
    unsubscribe()

    entry.options.pop(CONF_ALARM_ENTITY_ID)
    entry.options["dashboard_entities"] = ["light.room", "cover.room", "climate.room"]
    unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)
    before = len(calls)
    for entity_id in entry.options["dashboard_entities"]:
        state_callbacks[-1](SimpleNamespace(data={"entity_id": entity_id}))
    assert len(calls) == before + 3
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "light.unselected"}))
    assert len(calls) == before + 3
    old = SimpleNamespace(state="on", attributes={"brightness": 128})
    new = SimpleNamespace(state="on", attributes={"brightness": 128, "linkquality": 45})
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "light.room", "old_state": old, "new_state": new}))
    assert len(calls) == before + 3, "unrendered changes must not wake the device"
    new.attributes["brightness"] = 200
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "light.room", "old_state": old, "new_state": new}))
    assert len(calls) == before + 4
    state_callbacks[-1](SimpleNamespace(data={"entity_id": "binary_sensor.front_door", "old_state": old, "new_state": old}))
    assert len(calls) == before + 5, "Alarmo keeps its full event path"
    unsubscribe()


@pytest.mark.parametrize("status_enabled", [None, False, True])
@pytest.mark.parametrize(
    ("entity_id", "hidden_only"),
    [
        ("weather.home", True),
        ("light.hidden", True),
        ("switch.hidden_action", True),
        ("light.visible", False),
        ("light.untitled", False),
        ("switch.untitled_action", False),
        ("light.shared_tile", False),
        ("switch.shared_actions", False),
        ("weather.shared", False),
    ],
)
def test_display_bridge_tracking_filters_hidden_status_sources(
    monkeypatch: pytest.MonkeyPatch,
    status_enabled: bool | None,
    entity_id: str,
    hidden_only: bool,
) -> None:
    from homeassistant.helpers import dispatcher

    callbacks: list[Any] = []
    notifications: list[str] = []
    monkeypatch.setattr(
        dispatcher, "async_dispatcher_connect", lambda *_args: lambda: None
    )
    monkeypatch.setattr(
        runtime_manager, "_async_schedule_display_bridge_notify",
        lambda *_args: notifications.append("notify"),
    )

    def action(source: str, page: str) -> dict[str, Any]:
        return {
            "domain": "script", "service": "turn_on",
            "target": {"entity_id": "script.example"},
            "dashboard": {"state_entity_id": source, "page": page},
        }

    entry = _entry(options={
        CONF_DEVICE_UI_ENABLED: True,
        "weather_entity_id": entity_id if entity_id.startswith("weather.") else "weather.home",
        "dashboard_entities": ["light.hidden", "light.visible", "light.untitled", "light.shared_tile"],
        "dashboard_entity_display_overrides": {
            "light.hidden": {"page": "C300X"},
            "light.visible": {"page": "Room"},
            "light.shared_tile": {"page": "C300X"},
        },
        "actions": {
            "hidden": action("switch.hidden_action", "C300X"),
            "untitled": action("switch.untitled_action", ""),
            "shared_tile": action("light.shared_tile", "Room"),
            "hidden_visible_tile": action("light.visible", "C300X"),
            "shared_hidden": action("switch.shared_actions", "C300X"),
            "shared_visible": action("switch.shared_actions", "Room"),
            "shared_weather": action("weather.shared", "Room"),
        },
    })
    if status_enabled is not None:
        entry.options["dashboard_status_page_enabled"] = status_enabled
    hass = SimpleNamespace(
        data={},
        bus=SimpleNamespace(
            async_listen=lambda _event, callback: callbacks.append(callback) or (lambda: None)
        ),
    )
    unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)
    event = SimpleNamespace(data={
        "entity_id": entity_id,
        "old_state": SimpleNamespace(state="off", attributes={}),
        "new_state": SimpleNamespace(state="on", attributes={}),
    })
    callbacks[0](event)
    assert notifications == ([] if status_enabled is False and hidden_only else ["notify"])
    unsubscribe()
    if status_enabled is False:
        notifications.clear()
        entry.options["dashboard_status_page_enabled"] = True
        unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)
        callbacks[-1](event)
        assert notifications == ["notify"]
        unsubscribe()


def test_hidden_status_tracking_preserves_alarm_union_and_cleanup(monkeypatch) -> None:
    from homeassistant.helpers import dispatcher

    callbacks: list[Any] = []
    alarmo_callbacks: list[Any] = []
    notifications: list[str] = []
    unsubs: list[str] = []
    monkeypatch.setattr(
        dispatcher, "async_dispatcher_connect",
        lambda _hass, _signal, callback: alarmo_callbacks.append(callback)
        or (lambda: unsubs.append("alarmo")),
    )
    monkeypatch.setattr(
        runtime_manager, "_async_schedule_display_bridge_notify",
        lambda *_args: notifications.append("notify"),
    )
    entry = _entry(options={
        CONF_DEVICE_UI_ENABLED: True,
        CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        "dashboard_status_page_enabled": False,
        "alarm_page_entity_id": "light.quick",
        "dashboard_entities": ["light.quick", "binary_sensor.door", "binary_sensor.added"],
        "dashboard_entity_display_overrides": {
            entity_id: {"page": "C300X"}
            for entity_id in ("light.quick", "binary_sensor.door", "binary_sensor.added")
        },
    })
    sensors = {"binary_sensor.door": {}}
    hass = SimpleNamespace(
        data={"alarmo": {"sensor_handler": SimpleNamespace(_config=sensors)}},
        bus=SimpleNamespace(
            async_listen=lambda _event, callback: callbacks.append(callback)
            or (lambda: unsubs.append("state"))
        ),
    )
    unsubscribe = runtime_manager._async_track_display_bridge_updates(hass, entry)

    def change(entity_id: str) -> None:
        callbacks[0](SimpleNamespace(data={
            "entity_id": entity_id,
            "old_state": SimpleNamespace(state="off", attributes={}),
            "new_state": SimpleNamespace(state="on", attributes={}),
        }))

    for entity_id in ("alarm_control_panel.home", "light.quick", "binary_sensor.door"):
        change(entity_id)
    assert len(notifications) == 3
    change("binary_sensor.added")
    assert len(notifications) == 3
    sensors["binary_sensor.added"] = {}
    alarmo_callbacks[0]()
    change("binary_sensor.added")
    assert len(notifications) == 5
    sensors.pop("binary_sensor.door")
    alarmo_callbacks[0]()
    change("binary_sensor.door")
    assert len(notifications) == 6
    unsubscribe()
    assert unsubs == ["state", "alarmo"]


def test_display_bridge_tracking_skips_when_disabled_or_unconfigured() -> None:
    assert (
        runtime_manager._async_track_display_bridge_updates(
            "hass",
            _entry(options={CONF_DEVICE_UI_ENABLED: False}),
        )
        is None
    )
    assert (
        runtime_manager._async_track_display_bridge_updates(
            "hass",
            _entry(options={CONF_DEVICE_UI_ENABLED: True}),
        )
        is None
    )


def test_display_bridge_notify_skips_offline_entries() -> None:
    jobs: list[Any] = []
    entry = _entry()
    entry.runtime_data = SimpleNamespace(
        connection_state=SimpleNamespace(available=False),
    )
    hass = SimpleNamespace(add_job=lambda *args: jobs.append(args))

    runtime_manager._async_schedule_display_bridge_notify(hass, entry)

    assert jobs == []


@pytest.mark.parametrize("explicit_none", [False, True])
def test_display_bridge_notify_skips_missing_runtime(explicit_none: bool) -> None:
    entry = SimpleNamespace()
    if explicit_none:
        entry.runtime_data = None

    asyncio.run(runtime_manager._async_notify_display_bridge_alarm_if_listening(None, entry))


def test_display_bridge_notify_preserves_revision_between_ui_waiters() -> None:
    calls: list[str] = []

    class FakeApi:
        def __init__(self, waiters: int | None) -> None:
            self.waiters = waiters

        async def async_diagnostics(self) -> dict[str, Any]:
            calls.append(f"diagnostics:{self.waiters}")
            return {"ui_event_waiters": self.waiters}

        async def async_notify_display_bridge_event(self, topic: str) -> dict[str, Any]:
            calls.append(f"event:{topic}")
            return {"ok": True}

    entry = _entry()
    entry.runtime_data = SimpleNamespace(api=FakeApi(0))
    asyncio.run(runtime_manager._async_notify_display_bridge_alarm_if_listening(None, entry))

    entry.runtime_data.api = FakeApi(1)
    asyncio.run(runtime_manager._async_notify_display_bridge_alarm_if_listening(None, entry))

    assert calls == ["event:alarm", "event:alarm"]


def test_display_bridge_notify_coalesces_inflight_jobs() -> None:
    calls: list[str] = []
    jobs: list[tuple[Any, ...]] = []

    class FakeApi:
        async def async_notify_display_bridge_event(self, topic: str) -> dict[str, Any]:
            calls.append(topic)
            return {"ok": True}

    runtime_data = SimpleNamespace(
        api=FakeApi(),
        connection_state=SimpleNamespace(available=True),
        display_bridge_alarm_notify_pending=False,
    )
    entry = _entry()
    entry.runtime_data = runtime_data
    hass = SimpleNamespace(add_job=lambda *args: jobs.append(args))

    runtime_manager._async_schedule_display_bridge_notify(hass, entry)
    runtime_manager._async_schedule_display_bridge_notify(hass, entry)

    assert len(jobs) == 1
    assert runtime_data.display_bridge_alarm_notify_pending is True

    asyncio.run(jobs[0][0](*jobs[0][1:]))

    assert calls == ["alarm"]
    assert runtime_data.display_bridge_alarm_notify_pending is False


def test_display_bridge_notify_keeps_changes_arriving_during_delivery() -> None:
    jobs: list[Any] = []
    calls: list[str] = []
    hass = SimpleNamespace(add_job=lambda *args: jobs.append(args))
    entry = _entry()

    class FakeApi:
        async def async_notify_display_bridge_event(self, topic: str) -> dict[str, Any]:
            calls.append(topic)
            if len(calls) == 1:
                runtime_manager._async_schedule_display_bridge_notify(hass, entry)
            return {"ok": True}

    entry.runtime_data = SimpleNamespace(api=FakeApi())
    runtime_manager._async_schedule_display_bridge_notify(hass, entry)
    asyncio.run(jobs[0][0](*jobs[0][1:]))
    assert len(jobs) == 1
    assert calls == ["alarm", "alarm"]
    assert not entry.runtime_data.display_bridge_alarm_notify_pending
    assert not entry.runtime_data.display_bridge_notify_dirty


def test_display_bridge_notify_ignores_stale_runtime() -> None:
    calls: list[str] = []

    class FakeApi:
        async def async_diagnostics(self) -> dict[str, Any]:
            calls.append("diagnostics")
            return {"ui_event_waiters": 1}

        async def async_notify_display_bridge_event(self, topic: str) -> dict[str, Any]:
            calls.append(f"event:{topic}")
            return {"ok": True}

    old_runtime = SimpleNamespace(
        api=FakeApi(),
        display_bridge_alarm_notify_pending=True,
    )
    entry = _entry()
    entry.runtime_data = SimpleNamespace(api=FakeApi())

    asyncio.run(
        runtime_manager._async_notify_display_bridge_alarm_if_listening(
            None,
            entry,
            old_runtime,  # type: ignore[arg-type]
        )
    )

    assert calls == []
    assert old_runtime.display_bridge_alarm_notify_pending is False


@pytest.mark.parametrize("off_by", ["setting", "patch_status", "no_display"])
def test_remove_stale_gui_entities_removes_registry_and_state(monkeypatch, off_by) -> None:  # noqa: ANN001
    import homeassistant.helpers.entity_registry as entity_registry

    class FakeRegistry:
        def __init__(self) -> None:
            self.removed: list[str] = []

        def async_get_entity_id(
            self,
            platform: str,
            domain: str,
            unique_id: str,
        ) -> str | None:
            assert domain == DOMAIN
            if unique_id.endswith("delete_latest_text_memo"):
                return f"{platform}.delete_latest_text_memo"
            return None

        def async_remove(self, entity_id: str) -> None:
            self.removed.append(entity_id)

    registry = FakeRegistry()
    state_removed: list[str] = []
    monkeypatch.setattr(entity_registry, "async_get", lambda _hass: registry)
    hass = SimpleNamespace(
        states=SimpleNamespace(async_remove=lambda entity_id: state_removed.append(entity_id))
    )
    # The Display integration is known to be off: by the setting, by the
    # station's patch status, or because the station has no display.
    entry = _entry(
        data={**_STATION, **({"device_display_supported": False} if off_by == "no_display" else {})},
        options={CONF_DEVICE_UI_ENABLED: False} if off_by == "setting" else {},
    )
    if off_by == "patch_status":
        entry.runtime_data = SimpleNamespace(qml_patch_status={"patched": False})

    runtime_manager._async_remove_stale_gui_dependent_entities(hass, entry)

    assert registry.removed == ["button.delete_latest_text_memo"]
    assert state_removed == ["button.delete_latest_text_memo"]


def test_unload_entry_cleans_runtime_callbacks_and_tasks() -> None:
    cancelled: list[str] = []
    callbacks: list[str] = []
    entry = _entry()
    entry.runtime_data = SimpleNamespace(
        loaded_platforms=("sensor", "camera"),
        connection_state=SimpleNamespace(
            expire_unavailable=lambda: callbacks.append("expire")
        ),
        resources=C300XRuntimeResources(
            unregister_event_registration=lambda: callbacks.append("registration"),
            unregister_display_bridge_updates=lambda: callbacks.append("display"),
            unregister_event_webhook=lambda: callbacks.append("event-webhook"),
            unregister_webhook=lambda: callbacks.append("webhook"),
            memos_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("memos")
            ),
            answering_machine_messages_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("messages")
            ),
        ),
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_unload_platforms=lambda _entry, platforms: _async_value(
                platforms == ("sensor", "camera")
            )
        ),
        data={
            DOMAIN: {
                DATA_RUNTIME_ENTRIES: {
                    entry.entry_id: entry.runtime_data,
                }
            }
        },
    )

    assert asyncio.run(integration.async_unload_entry(hass, entry)) is True

    assert callbacks == [
        "expire",
        "registration",
        "display",
        "event-webhook",
        "webhook",
    ]
    assert cancelled == ["memos", "messages"]
    assert entry.runtime_data.resources.memos_refresh_task is None
    assert entry.runtime_data.resources.answering_machine_messages_refresh_task is None
    assert hass.data[DOMAIN][DATA_RUNTIME_ENTRIES] == {}


def test_unload_entry_preserves_runtime_state_when_platform_unload_fails() -> None:
    cancelled: list[str] = []
    callbacks: list[str] = []
    entry = _entry()
    entry.runtime_data = SimpleNamespace(
        loaded_platforms=("sensor", "camera"),
        connection_state=SimpleNamespace(
            expire_unavailable=lambda: callbacks.append("expire")
        ),
        resources=C300XRuntimeResources(
            unregister_event_registration=lambda: callbacks.append("registration"),
            unregister_display_bridge_updates=lambda: callbacks.append("display"),
            unregister_event_webhook=lambda: callbacks.append("event-webhook"),
            unregister_webhook=lambda: callbacks.append("webhook"),
            memos_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("memos")
            ),
            answering_machine_messages_refresh_task=SimpleNamespace(
                cancelling=lambda: 0,
                cancel=lambda: cancelled.append("messages")
            ),
        ),
    )
    entry_locks.entry_lock(entry.entry_id, "message_refresh:memos")
    entry_locks.entry_lock(entry.entry_id, "ring_capture")
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_unload_platforms=lambda _entry, _platforms: _async_value(False)
        ),
        data={
            DOMAIN: {
                DATA_RUNTIME_ENTRIES: {
                    entry.entry_id: entry.runtime_data,
                }
            }
        },
    )

    assert asyncio.run(integration.async_unload_entry(hass, entry)) is False

    assert callbacks == []
    assert cancelled == []
    assert entry.runtime_data.resources.memos_refresh_task is not None
    assert (
        entry.runtime_data.resources.answering_machine_messages_refresh_task is not None
    )
    assert any(key[0] == entry.entry_id for key in entry_locks._locks)
    assert hass.data[DOMAIN][DATA_RUNTIME_ENTRIES] == {entry.entry_id: entry.runtime_data}


def test_startup_sync_stale_task_does_not_clear_new_runtime_task(monkeypatch) -> None:
    from homeassistant.helpers import dispatcher

    from custom_components.bticino_c300x import repair_issues

    async def _run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        repairs: list[str] = []
        dispatches: list[tuple[Any, ...]] = []

        async def _sync_device_state(self: runtime_manager.C300XRuntimeManager) -> None:
            started.set()
            await release.wait()

        def _repair(_hass: Any, entry: Any) -> None:
            repairs.append(entry.entry_id)

        def _dispatch(*args: Any) -> None:
            dispatches.append(args)

        monkeypatch.setattr(dispatcher, "async_dispatcher_send", _dispatch)
        monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", _repair)

        old_runtime = SimpleNamespace(
            resources=C300XRuntimeResources(startup_sync_task=None)
        )
        new_task = SimpleNamespace(cancel=lambda: None)
        entry = _entry()
        entry.runtime_data = old_runtime
        hass = SimpleNamespace(async_create_task=asyncio.create_task)
        manager = runtime_manager.C300XRuntimeManager(hass, entry)
        monkeypatch.setattr(
            runtime_manager.C300XRuntimeManager, "async_sync_device_state", _sync_device_state
        )
        manager.async_schedule_startup_sync()
        old_task = old_runtime.resources.startup_sync_task
        assert old_task is not None
        await started.wait()

        entry.runtime_data = SimpleNamespace(
            resources=C300XRuntimeResources(startup_sync_task=new_task)
        )
        release.set()
        await old_task

        assert old_runtime.resources.startup_sync_task is None
        assert entry.runtime_data.resources.startup_sync_task is new_task
        assert repairs == [entry.entry_id]
        assert dispatches

    asyncio.run(_run())


async def _async_value(value: Any) -> Any:
    return value


async def _async_empty(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    return {}


def _record_async(calls: list[str], value: str) -> Any:
    async def recorder(*_args: Any, **_kwargs: Any) -> None:
        calls.append(value)

    return recorder


# A set-up 3.1 entry: the config flow stored the station id.
_STATION = {CONF_STATION_ID: "c300x-0123456789ab"}


def _entry(
    *,
    data: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        domain=DOMAIN,
        data=data or {},
        options=options or {},
    )


def _activation_entry(*, options: dict[str, Any]) -> SimpleNamespace:
    """An entry set up with the capabilities its agent answered before the sync."""

    entry = _entry(options=options)
    entry.runtime_data = SimpleNamespace(capabilities={"stair_light": {"supported": True, "default_address": ""}})
    return entry


def _hass_with_config_updates() -> tuple[SimpleNamespace, list[dict[str, Any]]]:
    updates: list[dict[str, Any]] = []

    def _update_entry(entry: SimpleNamespace, **kwargs: Any) -> None:
        updates.append(kwargs)
        if "data" in kwargs:
            entry.data = kwargs["data"]
        if "options" in kwargs:
            entry.options = kwargs["options"]

    return (
        SimpleNamespace(
            config=SimpleNamespace(location_name="HA Test"),
            config_entries=SimpleNamespace(async_update_entry=_update_entry),
        ),
        updates,
    )


class _ActivationApi:
    def __init__(
        self,
        status: dict[str, Any],
        *,
        items: list[dict[str, Any]] | None = None,
        error: type[Exception] | None = None,
    ) -> None:
        self._status = status
        self._items = list(items or [])
        self._error = error
        self.configured: list[tuple[bool, bool, list[dict[str, Any]]]] = []
        self.stair_light_addresses: list[str] = []

    async def async_auth_config_status(self) -> dict[str, Any]:
        if self._error is not None:
            raise self._error("unsupported")
        return self._status

    async def async_validate_setup(self) -> dict[str, Any]:
        # The agent at dev 1, address 1 switches its own address without one configured.
        address = self._status.get("stair_light_default_address") or "11"
        return {"capabilities": {"stair_light": {"supported": True, "default_address": address}}}

    async def async_activations(self) -> dict[str, Any]:
        if self._error is not None:
            raise self._error("unsupported")
        return {"items": [{"source": "config", **item} for item in self._items]}

    async def async_configure_device_activations(
        self,
        *,
        enabled: bool,
        auto_discover: bool,
        items: list[dict[str, Any]],
        stair_light_address: str,
    ) -> None:
        self.configured.append((enabled, auto_discover, items))
        self.stair_light_addresses.append(stair_light_address)
        self._status.update(
            {
                "activations_enabled": enabled,
                "activations_auto_discover": auto_discover,
                "stair_light_default_address": stair_light_address,
            }
        )
        self._items = list(items)


class _DisplayBridgeApi:
    def __init__(self, status: dict[str, Any], *, error: Exception | None = None) -> None:
        self._status = status
        self._error = error
        self.configured: list[tuple[bool, str, str]] = []
        self.notifications: list[str] = []

    async def async_notify_display_bridge_event(self, topic: str, *, unread: bool) -> None:
        assert unread is False
        self.notifications.append(topic)

    async def async_display_bridge_status(self) -> dict[str, Any]:
        if self._error is not None:
            raise self._error
        return self._status

    async def async_configure_display_bridge(
        self,
        *,
        enabled: bool,
        webhook_url: str,
        shared_secret: str,
    ) -> None:
        self.configured.append((enabled, webhook_url, shared_secret))


class _DeviceUserApi:
    def __init__(self, status: dict[str, Any], *, error: Exception | None = None) -> None:
        self._status = status
        self._error = error
        self._ensure_status: dict[str, Any] | None = None
        self.ensure_labels: list[str] = []

    async def async_device_user_status(self) -> dict[str, Any]:
        if self._error is not None:
            raise self._error
        return self._status

    async def async_ensure_homeassistant_user(self, *, account_label: str) -> dict[str, Any]:
        self.ensure_labels.append(account_label)
        if self._ensure_status is not None:
            return self._ensure_status
        return {
            "homeassistant_user_present": True,
            "media_identity_available": True,
            "routes_consistent": True,
            "device_routing_applied": True,
            "media_user_label_applied": True,
        }


class _SelfTestApi:
    def __init__(
        self,
        status: dict[str, Any],
        *,
        error: Exception | None = None,
    ) -> None:
        self._status = status
        self._error = error

    async def async_self_test(self) -> dict[str, Any]:
        if self._error is not None:
            raise self._error
        return self._status


class _SetupApi:
    def __init__(
        self,
        session: Any,
        base_url: str,
        token: str,
        maintenance_token: str,
    ) -> None:
        self.session = session
        self.base_url = base_url
        self.token = token
        self.maintenance_token = maintenance_token

    async def async_validate_setup(self) -> dict[str, Any]:
        return {
            "version": "1.2.0",
            "capabilities": {"doorbell_video": {"supported": True}},
        }

    async def async_self_test(self) -> dict[str, Any]:
        return {"ok": True, "checks": {}}

    async def async_outdoor_units(self) -> Any:
        return normalize_outdoor_units({"units": []})

    async def async_calls(self) -> Any:
        return normalize_calls({"calls": []})


class _RecoveringSetupApi:
    def __init__(self) -> None:
        self.calls = 0

    async def async_validate_setup(self) -> dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            raise api_errors.C300XAgentApiError("offline")
        return {"version": "1.2.0"}


def test_setup_reads_the_patch_status_before_cleaning_up_gui_buttons() -> None:
    """The cleanup asks whether the Display patch is active. _store_runtime_data
    replaces runtime_data with a fresh object whose qml_patch_status is empty,
    so running the cleanup before the platform-gate step answers "no patch" for
    every entry -- and tears down exactly the buttons that step was meant to
    protect, which the button platform then re-creates."""

    source = (
        ROOT / "custom_components" / "bticino_c300x" / "runtime_manager.py"
    ).read_text(encoding="utf-8")
    body = source[source.index("async def async_prepare") : source.index("async def async_validate_agent")]

    assert body.index("async_sync_platform_gate_state()") < body.index(
        "_async_remove_stale_gui_dependent_entities("
    )
    assert body.index("_async_remove_stale_gui_dependent_entities(") < body.index(
        "async_forward_platforms()"
    )


@pytest.mark.parametrize("status", [{"patched": True}, {}, {"patched": None}, None])
@pytest.mark.parametrize("available", [False, True])
def test_remove_stale_gui_entities_leaves_patch_backed_buttons_alone(monkeypatch, status, available) -> None:  # noqa: ANN001
    """An unknown or active Display state removes nothing: removing and
    re-adding the buttons on every setup discarded the user's own entity id,
    name, area and hidden flags each time."""

    import homeassistant.helpers.entity_registry as entity_registry

    class FakeRegistry:
        def __init__(self) -> None:
            self.removed: list[str] = []

        def async_get_entity_id(
            self,
            platform: str,
            domain: str,
            unique_id: str,
        ) -> str | None:
            return f"{platform}.delete_latest_text_memo"

        def async_remove(self, entity_id: str) -> None:
            self.removed.append(entity_id)

    registry = FakeRegistry()
    monkeypatch.setattr(entity_registry, "async_get", lambda _hass: registry)
    state_removed: list[str] = []
    hass = SimpleNamespace(states=SimpleNamespace(async_remove=state_removed.append))
    entry = _entry(data=dict(_STATION))
    entry.runtime_data = SimpleNamespace(
        qml_patch_status=status,
        connection_state=SimpleNamespace(available=available),
    )

    runtime_manager._async_remove_stale_gui_dependent_entities(hass, entry)

    assert registry.removed == []
    assert state_removed == []


def test_changed_home_page_button_mode_reapplies_the_display_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A saved home-page button mode must reach the device on its own.

    The mode is baked into the HomePage.qml that the Display patch generates,
    and saving options only reloads the entry. Home Assistant never calls
    turn_on again on a switch that is already on, and no other apply action
    exists, so without this the new mode would appear only after the
    Display-patch switch had been turned off and on.
    """

    import custom_components.bticino_c300x.qml_patch as qml_patch
    from custom_components.bticino_c300x.runtime_manager import _entry_update_listener

    calls: list[str] = []

    async def reload(entry_id: str) -> None:
        calls.append(entry_id)

    async def apply_patch(entry: object) -> dict[str, object]:
        calls.append("apply")
        return {"patched": True}

    monkeypatch.setattr(qml_patch, "async_apply_qml_patch_and_confirm", apply_patch)
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_reload=reload)
    )
    entry = types.SimpleNamespace(
        entry_id="entry-1",
        data={"agent_host": "test"},
        options={},
        runtime_data=types.SimpleNamespace(qml_patch_status={"patched": True}),
    )
    listener = _entry_update_listener(entry)

    # An unrelated option must not touch the device.
    entry.options["video_enabled"] = True
    asyncio.run(listener(hass, entry))
    assert calls == ["entry-1"]

    # An absent key is the stock layout, so storing it is no change and must
    # not restart the device GUI.
    calls.clear()
    entry.options["dashboard_dynamic_homepage"] = True
    asyncio.run(listener(hass, entry))
    assert calls == ["entry-1"]

    # Choosing side by side re-applies before the reload, because the
    # re-apply needs the runtime data that the reload replaces.
    calls.clear()
    entry.options["dashboard_dynamic_homepage"] = False
    asyncio.run(listener(hass, entry))
    assert calls == ["apply", "entry-1"]

    # And back to the stock layout.
    calls.clear()
    entry.options["dashboard_dynamic_homepage"] = True
    asyncio.run(listener(hass, entry))
    assert calls == ["apply", "entry-1"]

    # Side by side kept in setup data, then the option dropped: the absent
    # option falls back to the data, so the layout changes and re-applies.
    calls.clear()
    entry.data["dashboard_dynamic_homepage"] = False
    entry.options.pop("dashboard_dynamic_homepage")
    asyncio.run(listener(hass, entry))
    assert calls == ["apply", "entry-1"]


def test_home_page_button_mode_is_not_applied_without_an_active_display_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing is applied to a device whose Display patch is not active."""

    import custom_components.bticino_c300x.qml_patch as qml_patch
    from custom_components.bticino_c300x.runtime_manager import _entry_update_listener

    calls: list[str] = []

    async def reload(entry_id: str) -> None:
        calls.append(entry_id)

    async def apply_patch(entry: object) -> dict[str, object]:
        calls.append("apply")
        return {}

    monkeypatch.setattr(qml_patch, "async_apply_qml_patch_and_confirm", apply_patch)
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_reload=reload)
    )
    entry = types.SimpleNamespace(
        entry_id="entry-1",
        data={"agent_host": "test"},
        options={},
        runtime_data=types.SimpleNamespace(qml_patch_status={"patched": False}),
    )
    listener = _entry_update_listener(entry)
    entry.options["dashboard_dynamic_homepage"] = False
    asyncio.run(listener(hass, entry))
    assert calls == ["entry-1"]


def test_failed_home_page_reapply_still_reloads_the_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A device error must not strand the entry on the previous options."""

    import custom_components.bticino_c300x.qml_patch as qml_patch
    from custom_components.bticino_c300x.api_errors import C300XAgentApiError
    from custom_components.bticino_c300x.runtime_manager import _entry_update_listener

    calls: list[str] = []

    async def reload(entry_id: str) -> None:
        calls.append(entry_id)

    async def apply_patch(entry: object) -> dict[str, object]:
        calls.append("apply")
        raise C300XAgentApiError("device unreachable")

    monkeypatch.setattr(qml_patch, "async_apply_qml_patch_and_confirm", apply_patch)
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_reload=reload)
    )
    entry = types.SimpleNamespace(
        entry_id="entry-1",
        data={"agent_host": "test"},
        options={"dashboard_dynamic_homepage": True},
        runtime_data=types.SimpleNamespace(qml_patch_status={"patched": True}),
    )
    listener = _entry_update_listener(entry)
    entry.options["dashboard_dynamic_homepage"] = False
    asyncio.run(listener(hass, entry))
    assert calls == ["apply", "entry-1"]


def test_migrate_entry_leaves_the_home_page_layout_as_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The migration no longer pins an absent layout to the fixed pair.

    An absent key is the stock layout everywhere it is read; a stored value,
    in setup data or in options, stays what it is.
    """

    monkeypatch.setattr(integration.secrets, "token_urlsafe", lambda n: f"token-{n}")

    def migrate(data: dict[str, Any], options: dict[str, Any], minor: int = 1) -> dict[str, Any]:
        updates: list[dict[str, Any]] = []
        entry = SimpleNamespace(data=data, options=options, minor_version=minor)
        hass = SimpleNamespace(
            config_entries=SimpleNamespace(
                async_update_entry=lambda _entry, **kwargs: updates.append(kwargs)
            )
        )
        assert asyncio.run(integration.async_migrate_entry(hass, entry)) is True
        return updates[0] if updates else {}

    update = migrate({CONF_AGENT_HOST: "192.0.2.60"}, {})
    assert "dashboard_dynamic_homepage" not in update["data"]
    assert "dashboard_dynamic_homepage" not in update["options"]
    assert update["minor_version"] == 4
    for stored in (True, False):
        update = migrate({CONF_AGENT_HOST: "192.0.2.60", "dashboard_dynamic_homepage": stored}, {})
        assert update["data"]["dashboard_dynamic_homepage"] is stored
        update = migrate({CONF_AGENT_HOST: "192.0.2.60"}, {"dashboard_dynamic_homepage": stored})
        assert "dashboard_dynamic_homepage" not in update["data"]
        assert update["options"]["dashboard_dynamic_homepage"] is stored


@pytest.mark.parametrize(
    ("data", "options", "expected"),
    [
        ({}, {}, True),
        ({}, {"dashboard_dynamic_homepage": True}, True),
        ({}, {"dashboard_dynamic_homepage": False}, False),
        ({"dashboard_dynamic_homepage": False}, {}, False),
        ({"dashboard_dynamic_homepage": True}, {}, True),
        ({"dashboard_dynamic_homepage": False}, {"dashboard_dynamic_homepage": True}, True),
    ],
    ids=["absent", "stock", "side_by_side", "data_side_by_side", "data_stock", "option_wins"],
)
def test_display_patch_apply_sends_the_stored_home_page_layout(data, options, expected) -> None:
    """True or an absent key is the stock layout, False the fixed pair."""

    from custom_components.bticino_c300x.qml_patch import _apply_full_patch_action

    api = SimpleNamespace(async_apply_qml_patch=AsyncMock())
    entry = SimpleNamespace(options=options, data=data, runtime_data=SimpleNamespace(api=api))
    asyncio.run(_apply_full_patch_action(entry)())
    api.async_apply_qml_patch.assert_awaited_once_with(dynamic_homepage=expected)


def test_migrate_entry_drops_light_activations_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Activations stored as "light" are removed from data and options, once."""

    monkeypatch.setattr(integration.secrets, "token_urlsafe", lambda n: f"token-{n}")
    # As an actuator, a light at address 20 would open outdoor unit 20's door.
    light = {"id": "lamp", "name": "Lamp", "type": "light", "addressMode": "manual", "address": "20"}
    lock = {"id": "front", "name": "Front", "type": "lock", "addressMode": "manual", "address": "21"}

    def migrate(minor: int) -> list[dict[str, Any]]:
        updates: list[dict[str, Any]] = []
        entry = SimpleNamespace(
            data={CONF_AGENT_HOST: "192.0.2.60", "device_activations": [light, lock]},
            options={"device_activations": [light]},
            minor_version=minor,
        )
        hass = SimpleNamespace(
            config_entries=SimpleNamespace(
                async_update_entry=lambda _entry, **kwargs: updates.append(kwargs)
            )
        )
        assert asyncio.run(integration.async_migrate_entry(hass, entry)) is True
        return updates

    update, = migrate(3)
    assert update["data"]["device_activations"] == [lock]
    assert update["options"]["device_activations"] == []
    assert update["minor_version"] == 4
    # An entry at the current minor version had its items migrated already.
    update, = migrate(4)
    assert update["data"]["device_activations"] == [light, lock]
    assert update["options"]["device_activations"] == [light]


@pytest.mark.parametrize(("data", "info", "removed"), [
    # The model the agent named last, and the live answer.
    ({"station_model": "C100X"}, {"model": None, "display_kind": None}, ["button.reload_gui"]),
    ({}, {"model": "C100X", "display_kind": "qt5_ondisk"}, ["button.reload_gui"]),
    ({"station_model": "C300X"}, {"model": None, "display_kind": None}, []),
    ({}, {"model": None, "display_kind": None}, []),
    ({}, {"model": "C300X", "display_kind": "qt5_rcc"}, []),
])
def test_a_c100x_entry_loses_the_display_reload_button_of_an_offline_start(
    monkeypatch, data, info, removed,
) -> None:  # noqa: ANN001
    import homeassistant.helpers.entity_registry as entity_registry

    class FakeRegistry:
        def __init__(self) -> None:
            self.removed: list[str] = []

        def async_get_entity_id(self, platform: str, domain: str, unique_id: str) -> str | None:
            return "button.reload_gui" if unique_id == f"{_STATION[CONF_STATION_ID]}_reload_gui" else None

        def async_remove(self, entity_id: str) -> None:
            self.removed.append(entity_id)

    registry = FakeRegistry()
    monkeypatch.setattr(entity_registry, "async_get", lambda _hass: registry)
    hass = SimpleNamespace(states=SimpleNamespace(async_remove=lambda _entity_id: None))
    entry = _entry(data={**_STATION, **data}, options={CONF_DEVICE_UI_ENABLED: True})
    entry.runtime_data = SimpleNamespace(agent_info=info, qml_patch_status={}, capabilities={})
    monkeypatch.setattr(runtime_manager, "entry_device_ui_effective", lambda _entry: True)

    runtime_manager._async_remove_stale_gui_dependent_entities(hass, entry)

    assert registry.removed == removed


@pytest.mark.parametrize("answer", [
    {"model": "C100X", "display_kind": "qt5_ondisk", "capabilities": {}},
    api_errors.C300XAgentApiError("offline"),
])
def test_setup_keeps_the_model_the_agent_names(monkeypatch, answer) -> None:  # noqa: ANN001
    import custom_components.bticino_c300x.agent_update as agent_update

    hass, updates = _hass_with_config_updates()
    entry = _entry(data={"station_model": "C300X"})
    manager = runtime_manager.C300XRuntimeManager(hass, entry)
    manager.api = SimpleNamespace(async_validate_setup=AsyncMock(
        side_effect=answer if isinstance(answer, Exception) else None,
        return_value=None if isinstance(answer, Exception) else answer,
    ))
    monkeypatch.setattr(runtime_manager, "_async_start_setup_recovery", lambda *_args: lambda: None)
    monkeypatch.setattr(agent_update, "async_load_packaged_bundle_metadata", AsyncMock(return_value={}))
    monkeypatch.setattr(agent_update, "compare_agent_bundle", lambda *_args, **_kwargs: None)

    asyncio.run(manager.async_validate_agent())

    expected = "C300X" if isinstance(answer, Exception) else "C100X"
    assert entry.data["station_model"] == expected
    assert updates == ([] if isinstance(answer, Exception) else [
        {"data": {"station_model": "C300X", "device_display_supported": False}},
        {"data": {"station_model": "C100X", "device_display_supported": False}},
    ])
