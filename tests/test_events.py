from __future__ import annotations

import asyncio
import types
from dataclasses import dataclass, field
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bticino_c300x import events as events_module
from custom_components.bticino_c300x.data import C300XRuntimeResources
from custom_components.bticino_c300x.events import (
    _filter_events_for_active_entities,
    async_request_agent_event_registration,
    async_start_agent_event_registration,
    event_token_fingerprint,
)


class _ScheduledCall:
    def __init__(self, delay: int, callback: Any) -> None:
        self.delay = delay
        self.callback = callback
        self.canceled = False

    def __call__(self) -> None:
        self.canceled = True


class _FakeDispatcher:
    def __init__(self) -> None:
        self.signals: list[tuple[str, str]] = []
        self.listeners: list[tuple[Any, str, Any]] = []

    def async_dispatcher_connect(self, hass, signal, callback):
        listener = (hass, signal, callback)
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def async_dispatcher_send(self, hass: HomeAssistant, signal: str, entry_id: str, *args: Any) -> None:
        self.signals.append((signal, entry_id))
        for listener_hass, listener_signal, callback in list(self.listeners):
            if listener_hass is hass and listener_signal == signal:
                callback(entry_id, *args)


class _FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[_ScheduledCall] = []

    def async_call_later(
        self,
        hass: HomeAssistant,
        delay: int,
        callback: Any,
    ) -> _ScheduledCall:
        call = _ScheduledCall(delay, callback)
        self.calls.append(call)
        return call

    def reset(self) -> None:
        self.calls = []


fake_dispatcher = _FakeDispatcher()
fake_scheduler = _FakeScheduler()
webhook_calls: list[tuple[str, dict[str, Any]]] = []


def _active_scheduled_delays() -> list[int]:
    return [call.delay for call in fake_scheduler.calls if not call.canceled]


def _active_scheduled_calls(delay: int) -> list[_ScheduledCall]:
    return [
        call
        for call in fake_scheduler.calls
        if call.delay == delay and not call.canceled
    ]


def _webhook_url(_: HomeAssistant, webhook_id: str, **kwargs: Any) -> str:
    webhook_calls.append((webhook_id, kwargs))
    return f"http://localhost:8123/webhook/{webhook_id}"


def _webhook_path(webhook_id: str) -> str:
    return f"/webhook/{webhook_id}"


@pytest.fixture(autouse=True)
def event_ha_boundary(monkeypatch):
    """Replace only this test's HA callbacks, never shared HA modules."""
    from homeassistant.components import webhook
    from homeassistant.helpers import entity_registry

    fake_dispatcher.signals.clear()
    fake_dispatcher.listeners.clear()
    fake_scheduler.reset()
    webhook_calls.clear()
    monkeypatch.setattr(webhook, "async_generate_url", _webhook_url)
    monkeypatch.setattr(webhook, "async_generate_path", _webhook_path)
    monkeypatch.setattr(events_module, "async_dispatcher_send", fake_dispatcher.async_dispatcher_send)
    monkeypatch.setattr(events_module, "async_dispatcher_connect", fake_dispatcher.async_dispatcher_connect)
    monkeypatch.setattr(events_module, "async_call_later", fake_scheduler.async_call_later)
    monkeypatch.setattr(entity_registry, "async_get", lambda hass: hass.entity_registry)


class _FakeApi:
    def __init__(
        self,
        responses: list[Any],
        *,
        subscriptions: list[dict[str, Any]] | Exception | None = None,
        subscription_lists: list[list[dict[str, Any]] | Exception] | None = None,
    ) -> None:
        self.responses = list(responses)
        self.subscriptions = subscriptions
        self.subscription_lists = list(subscription_lists or [])
        self.list_calls = 0
        self.subscription_calls: list[tuple[str, str, list[str]]] = []
        self.delete_calls: list[str] = []

    async def async_list_event_subscriptions(self) -> dict[str, Any]:
        self.list_calls += 1
        if self.subscription_lists:
            response_or_error = self.subscription_lists.pop(0)
            if isinstance(response_or_error, Exception):
                raise response_or_error
            return {"subscriptions": response_or_error}
        if isinstance(self.subscriptions, Exception):
            raise self.subscriptions
        return {"subscriptions": self.subscriptions or []}

    async def async_register_event_subscription(
        self,
        *,
        callback_url: str,
        token: str,
        events: list[str],
    ) -> Any:
        self.subscription_calls.append((callback_url, token, list(events)))
        response_or_error = self.responses.pop(0)
        if isinstance(response_or_error, Exception):
            raise response_or_error
        return response_or_error

    async def async_delete_event_subscription(self, subscription_id: str) -> None:
        self.delete_calls.append(subscription_id)


@dataclass
class _FakeConnectionState:
    available: bool = True
    connection_state: str = "connected"
    reconnect_count: int = 0
    event_subscription_event_count: int | None = None
    event_subscription_last_attempt_at: Any = None
    event_subscription_last_success_at: Any = None
    event_subscription_last_failure_at: Any = None
    event_subscription_last_error: str | None = None
    event_subscription_delivery_error: str | None = None
    event_subscription_no_local_address: bool = False
    last_connection_error: str | None = None
    last_reconnect_reason: str | None = None
    next_reconnect_delay_seconds: int | None = None
    was_reconnecting: bool = False
    expire_unavailable: Any = None

    def mark_connected(self) -> None:
        self.available = True
        self.connection_state = "connected"
        self.next_reconnect_delay_seconds = None
        self.was_reconnecting = False
        if self.expire_unavailable is not None:
            self.expire_unavailable()
            self.expire_unavailable = None

    def mark_reconnecting(self, reason: str, next_delay_seconds: int, error: str) -> None:
        self.connection_state = "reconnecting"
        self.last_reconnect_reason = reason
        self.last_connection_error = error
        self.next_reconnect_delay_seconds = next_delay_seconds
        self.was_reconnecting = True

    def mark_unavailable(self) -> None:
        if self.connection_state == "reconnecting":
            self.available = False

    def mark_event_subscription_attempt(
        self,
        _callback_url: str,
        event_count: int,
        now: Any,
    ) -> None:
        self.event_subscription_event_count = event_count
        self.event_subscription_last_attempt_at = now

    def mark_event_subscription_success(
        self,
        _subscription_id: str | None,
        event_count: int,
        _callback_url: str,
        now: Any,
    ) -> None:
        self.event_subscription_event_count = event_count
        self.event_subscription_last_success_at = now
        self.event_subscription_last_error = None

    def mark_event_subscription_failure(
        self,
        now: Any,
        error: str | None = None,
    ) -> None:
        self.event_subscription_last_failure_at = now
        self.event_subscription_last_error = error


class _FakeHass:
    def __init__(self) -> None:
        self.async_tasks: list[asyncio.Task[Any]] = []
        self.bus = _FakeBus()
        self.entity_registry = None

    def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self.async_tasks.append(task)
        return task


class _ThreadSafeFakeHass(_FakeHass):
    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[tuple[Any, tuple[Any, ...]]] = []

    def add_job(self, func: Any, *args: Any) -> None:
        self.jobs.append((func, args))


class _FakeBus:
    def __init__(self) -> None:
        self.listeners: dict[str, list[Any]] = {}

    def async_listen(self, event_type: str, callback: Any) -> Any:
        callbacks = self.listeners.setdefault(event_type, [])
        callbacks.append(callback)

        def _cancel() -> None:
            if callback in callbacks:
                callbacks.remove(callback)

        return _cancel

    def fire(self, event_type: str, data: dict[str, Any] | None = None) -> None:
        for callback in list(self.listeners.get(event_type, [])):
            callback(types.SimpleNamespace(event_type=event_type, data=data or {}))


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    options: dict[str, str | int] = field(default_factory=dict)
    data: dict[str, str] = field(
        default_factory=lambda: {
            "event_webhook_id": "event-hook",
            "event_webhook_token": "event-token",
        },
    )


async def _drain_hass_tasks(hass: _FakeHass) -> None:
    for _ in range(4):
        pending = [task for task in hass.async_tasks if not task.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


_ENTRY = types.SimpleNamespace(entry_id="entry-1", data={})


class _FakeEntityRegistry:
    def __init__(
        self,
        *,
        disabled: set[tuple[str, str]] | None = None,
        missing: set[tuple[str, str]] | None = None,
    ) -> None:
        self.disabled = disabled or set()
        self.missing = missing or set()

    def async_get_entity_id(
        self,
        domain: str,
        platform: str,
        unique_id: str,
    ) -> str | None:
        suffix = unique_id.split("_", 1)[1]
        if (domain, suffix) in self.missing:
            return None
        return f"{domain}.{unique_id}"

    def async_get(self, entity_id: str) -> Any:
        domain, unique_id = entity_id.split(".", 1)
        suffix = unique_id.split("_", 1)[1]
        disabled_by = "user" if (domain, suffix) in self.disabled else None
        return types.SimpleNamespace(disabled_by=disabled_by)


def test_async_start_agent_event_registration_reuses_ram_subscription() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscriptions=[
            {
                "id": "sub-a",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            }
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    webhook_calls.clear()

    asyncio.run(
        async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
        )
    )

    assert api.list_calls == 1
    assert api.subscription_calls == []
    assert webhook_calls == [
        (
            "event-hook",
            {
                "allow_internal": True,
                "allow_external": False,
                "allow_ip": True,
                "prefer_external": False,
            },
        )
    ]
    assert _active_scheduled_delays() == [events_module._SUBSCRIPTION_REFRESH_SECONDS]


def test_runtime_refresh_callback_runs_when_agent_subscription_is_created() -> None:
    api = _FakeApi([{"subscription": {"id": "sub-new"}}], subscriptions=[])
    hass = _FakeHass()
    calls: list[str] = []
    fake_scheduler.reset()
    webhook_calls.clear()

    async def _runtime_refresh() -> None:
        calls.append("refresh")

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
            on_runtime_registration_created=_runtime_refresh,
        )
        await _drain_hass_tasks(hass)

    asyncio.run(_run())

    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]
    assert calls == ["refresh"]


def test_runtime_refresh_callback_is_not_polled_for_reused_subscription() -> None:
    api = _FakeApi(
        [],
        subscriptions=[
            {
                "id": "sub-a",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            }
        ],
    )
    hass = _FakeHass()
    calls: list[str] = []
    fake_scheduler.reset()
    webhook_calls.clear()

    async def _runtime_refresh() -> None:
        calls.append("refresh")

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
            on_runtime_registration_created=_runtime_refresh,
        )
        await _drain_hass_tasks(hass)

    asyncio.run(_run())

    assert api.subscription_calls == []
    assert calls == []


def test_unavailable_expiry_schedules_dispatcher_thread_safely() -> None:
    hass = _ThreadSafeFakeHass()
    entry = _FakeEntry()
    state = _FakeConnectionState(connection_state="reconnecting")
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    events_module._schedule_unavailable_expiry(  # noqa: SLF001
        hass,  # type: ignore[arg-type]
        entry,  # type: ignore[arg-type]
        state,  # type: ignore[arg-type]
    )
    fake_scheduler.calls[0].callback()

    assert state.available is False
    assert fake_dispatcher.signals == []
    assert len(hass.jobs) == 1
    func, args = hass.jobs[0]
    func(*args)
    assert fake_dispatcher.signals == [
        ("bticino_c300x_connection_state_changed", "entry-1")
    ]


def test_async_start_agent_event_registration_reuses_matching_subscription_from_list() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscriptions=[
            {
                "id": "sub-a",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            },
            {
                "id": "sub-old",
                "callback_url": "http://old-ha.local:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            },
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    webhook_calls.clear()

    asyncio.run(
        async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
        )
    )

    assert api.list_calls == 1
    assert api.subscription_calls == []
    assert _active_scheduled_delays() == [events_module._SUBSCRIPTION_REFRESH_SECONDS]


def test_filter_events_for_active_entities_skips_disabled_internal_diagnostics() -> None:
    assert _filter_events_for_active_entities(
        ["agent.diagnostics_changed", "agent.restarted"],
        _ENTRY,
        _FakeEntityRegistry(disabled={("sensor", "agent_diagnostics")}),
    ) == ["agent.restarted"]


def test_event_delivery_does_not_depend_on_enabled_entities() -> None:
    # 2.x dropped door_unlock.started while the diagnostic event entity was
    # disabled, and rings while the doorbell entities were.
    events = [
        "doorbell.pressed", "doorbell.view_requested", "doorbell.media.closed",
        "door_unlock.started", "home_call.started", "call.caller_identified",
        "call.ended", "outdoor_units.changed", "system.metrics_changed",
    ]
    disabled = {
        ("event", "agent_event"), ("event", "doorbell_event"), ("sensor", "doorbell_state"),
        ("camera", "doorbell_camera"), ("binary_sensor", "home_call_active"),
        ("sensor", "device_cpu"), ("sensor", "device_load"), ("sensor", "device_memory"),
        ("sensor", "device_temperature"),
    }
    assert _filter_events_for_active_entities(
        events, _ENTRY, _FakeEntityRegistry(disabled=disabled),
    ) == events
    assert _filter_events_for_active_entities(
        events, _ENTRY, _FakeEntityRegistry(missing=disabled),
    ) == events


def test_filter_events_for_active_entities_keeps_metric_event_for_active_metric_sensor() -> None:
    assert _filter_events_for_active_entities(
        ["system.metrics_changed"],
        _ENTRY,
        _FakeEntityRegistry(
            disabled={
                ("sensor", "device_cpu"),
                ("sensor", "device_load"),
                ("sensor", "device_temperature"),
                ("camera", "doorbell_camera"),
            }
        ),
    ) == ["system.metrics_changed"]


def test_filter_events_for_active_entities_keeps_metric_event_for_active_camera_watchdog() -> None:
    assert _filter_events_for_active_entities(
        ["system.metrics_changed"],
        _ENTRY,
        _FakeEntityRegistry(
            disabled={
                ("sensor", "device_cpu"),
                ("sensor", "device_load"),
                ("sensor", "device_memory"),
                ("sensor", "device_temperature"),
            }
        ),
    ) == ["system.metrics_changed"]


def test_filter_events_for_active_entities_keeps_metric_event_for_safety_watchdog() -> None:
    assert _filter_events_for_active_entities(
        ["system.metrics_changed"],
        _ENTRY,
        _FakeEntityRegistry(
            disabled={
                ("camera", "doorbell_camera"),
                ("sensor", "device_cpu"),
                ("sensor", "device_load"),
                ("sensor", "device_memory"),
                ("sensor", "device_temperature"),
            }
        ),
    ) == ["system.metrics_changed"]


def test_filter_events_for_active_entities_keeps_missing_metrics_for_safety_watchdog() -> None:
    assert _filter_events_for_active_entities(
        ["system.metrics_changed"],
        _ENTRY,
        _FakeEntityRegistry(
            missing={
                ("camera", "doorbell_camera"),
                ("sensor", "device_cpu"),
                ("sensor", "device_load"),
                ("sensor", "device_memory"),
                ("sensor", "device_temperature"),
            }
        ),
    ) == ["system.metrics_changed"]


def test_filter_events_for_active_entities_skips_missing_default_disabled_diagnostics() -> None:
    assert _filter_events_for_active_entities(
        ["agent.diagnostics_changed"],
        _ENTRY,
        _FakeEntityRegistry(missing={("sensor", "agent_diagnostics")}),
    ) == []


def test_filter_events_for_active_entities_keeps_visible_event_for_event_entity() -> None:
    assert _filter_events_for_active_entities(
        ["door_unlock.started"],
        _ENTRY,
        _FakeEntityRegistry(),
    ) == ["door_unlock.started"]


def test_filter_events_for_active_entities_keeps_home_call_events_for_consumers() -> None:
    assert _filter_events_for_active_entities(
        ["home_call.started", "home_call.answered", "home_call.ended"],
        _ENTRY,
        _FakeEntityRegistry(disabled={("event", "agent_event")}),
    ) == ["home_call.started", "home_call.answered", "home_call.ended"]


def test_filter_events_for_active_entities_keeps_doorbell_state_events_for_sensor() -> None:
    assert _filter_events_for_active_entities(
        ["doorbell.pressed", "doorbell.view_requested", "doorbell.media.closed"],
        _ENTRY,
        _FakeEntityRegistry(disabled={("event", "agent_event")}),
    ) == ["doorbell.pressed", "doorbell.view_requested", "doorbell.media.closed"]


def test_async_start_agent_event_registration_registers_when_missing() -> None:
    api = _FakeApi([{"subscription": {"id": "sub-a"}}])
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    webhook_calls.clear()

    asyncio.run(
        async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
        )
    )

    assert api.list_calls == 1
    assert len(api.subscription_calls) == 1
    assert _active_scheduled_delays() == [events_module._SUBSCRIPTION_REFRESH_SECONDS]


def test_event_registration_periodic_refresh_posts_after_agent_lost_ram_subscription() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-new"}}],
        subscription_lists=[
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
            [],
        ],
    )
    hass = _FakeHass()
    fake_scheduler.reset()

    async def run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
        )
        await asyncio.sleep(0)
        refresh_calls = _active_scheduled_calls(
            events_module._SUBSCRIPTION_REFRESH_SECONDS
        )
        assert len(refresh_calls) == 1
        await refresh_calls[0].callback()
        await asyncio.sleep(0)

    asyncio.run(run())

    assert api.list_calls == 2
    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]


def test_event_registration_discovery_refresh_does_not_post_when_ram_subscription_exists() -> None:
    api = _FakeApi(
        [],
        subscription_lists=[
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    async def run() -> None:
        entry = _FakeEntry()
        connection_state = _FakeConnectionState()
        unregister = await async_start_agent_event_registration(
            hass,
            entry,  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)
        entry.runtime_data = types.SimpleNamespace(
            api=api,
            capabilities={},
            connection_state=connection_state,
            resources=C300XRuntimeResources(unregister_event_registration=unregister),
        )
        assert async_request_agent_event_registration(hass, entry) is True  # type: ignore[arg-type]
        await _drain_hass_tasks(hass)
        entry.runtime_data.resources.unregister_event_registration()

    asyncio.run(run())

    assert api.list_calls == 2
    assert api.subscription_calls == []
    assert _active_scheduled_delays() == []


@pytest.mark.parametrize("unload_before_start", [False, True])
def test_repeated_discovery_leaves_no_registration_after_cleanup(
    unload_before_start: bool,
) -> None:
    async def run() -> None:
        api = _FakeApi([], subscriptions=[{
            "id": "existing",
            "callback_url": "http://localhost:8123/webhook/event-hook",
            "token_fingerprint": event_token_fingerprint("event-token"),
            "events": ["agent.restarted"],
        }])
        hass = _FakeHass()
        entry = _FakeEntry()
        resources = C300XRuntimeResources()
        entry.runtime_data = types.SimpleNamespace(
            api=api, capabilities={}, connection_state=_FakeConnectionState(),
            resources=resources,
        )
        try:
            assert async_request_agent_event_registration(hass, entry)
            assert async_request_agent_event_registration(hass, entry)
            if not unload_before_start:
                await _drain_hass_tasks(hass)
                assert api.list_calls == 1
            resources.close()
            await _drain_hass_tasks(hass)
            assert _active_scheduled_delays() == []
            assert not any(hass.bus.listeners.values())
            assert resources.unregister_event_registration is None
            if unload_before_start:
                assert api.list_calls == 0
        finally:
            resources.close()
            await _drain_hass_tasks(hass)

    asyncio.run(run())


def test_event_registration_discovery_refresh_posts_after_agent_lost_ram_subscription() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-new"}}],
        subscription_lists=[
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
            [],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    async def run() -> None:
        entry = _FakeEntry()
        connection_state = _FakeConnectionState()
        unregister = await async_start_agent_event_registration(
            hass,
            entry,  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)
        entry.runtime_data = types.SimpleNamespace(
            api=api,
            capabilities={},
            connection_state=connection_state,
            resources=C300XRuntimeResources(unregister_event_registration=unregister),
        )
        assert async_request_agent_event_registration(hass, entry) is True  # type: ignore[arg-type]
        await _drain_hass_tasks(hass)
        entry.runtime_data.resources.unregister_event_registration()

    asyncio.run(run())

    assert api.list_calls == 2
    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]
    assert _active_scheduled_delays() == []


def test_event_registration_discovery_refresh_runs_runtime_registration_callback() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-new"}}],
        subscription_lists=[
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
            [],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    runtime_refreshes = 0

    async def _runtime_refresh() -> None:
        nonlocal runtime_refreshes
        runtime_refreshes += 1

    async def run() -> None:
        entry = _FakeEntry()
        connection_state = _FakeConnectionState()
        unregister = await async_start_agent_event_registration(
            hass,
            entry,  # type: ignore[arg-type]
            api,
            {},
            connection_state,
            on_runtime_registration_created=_runtime_refresh,
        )
        await asyncio.sleep(0)
        entry.runtime_data = types.SimpleNamespace(
            api=api,
            capabilities={},
            connection_state=connection_state,
            resources=C300XRuntimeResources(
                unregister_event_registration=unregister,
                on_runtime_registration_created=_runtime_refresh,
            ),
        )
        assert async_request_agent_event_registration(hass, entry) is True  # type: ignore[arg-type]
        await _drain_hass_tasks(hass)
        entry.runtime_data.resources.unregister_event_registration()

    asyncio.run(run())

    assert api.list_calls == 2
    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]
    assert runtime_refreshes == 1
    assert _active_scheduled_delays() == []


def test_event_registration_discovery_refresh_uses_backoff_when_agent_goes_offline() -> None:
    api = _FakeApi(
        [],
        subscription_lists=[
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
            RuntimeError("agent offline"),
        ],
    )
    hass = _FakeHass()
    connection_state = _FakeConnectionState()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    async def run() -> None:
        entry = _FakeEntry()
        unregister = await async_start_agent_event_registration(
            hass,
            entry,  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)
        entry.runtime_data = types.SimpleNamespace(
            api=api,
            capabilities={},
            connection_state=connection_state,
            resources=C300XRuntimeResources(unregister_event_registration=unregister),
        )
        assert async_request_agent_event_registration(hass, entry) is True  # type: ignore[arg-type]
        await _drain_hass_tasks(hass)

    asyncio.run(run())

    assert api.list_calls == 2
    assert api.subscription_calls == []
    assert connection_state.connection_state == "reconnecting"
    assert connection_state.next_reconnect_delay_seconds == 30
    assert sorted(_active_scheduled_delays()) == [15, 30]


def test_async_start_agent_event_registration_updates_event_set_mismatch() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscriptions=[
            {
                "id": "old-sub",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "events": [],
            }
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    connection_state = _FakeConnectionState()
    asyncio.run(
        async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
    )

    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]
    assert api.delete_calls == []
    assert connection_state.connection_state == "connected"
    assert _active_scheduled_delays() == [events_module._SUBSCRIPTION_REFRESH_SECONDS]


@pytest.mark.parametrize("seconds", [0, 30])
def test_stair_light_retrigger_subscription_is_opt_in(seconds: int) -> None:
    api = _FakeApi([{"subscription": {"id": "stair-events"}}], subscriptions=[])
    entry = _FakeEntry()
    entry.options = {"stair_light_on_time": seconds}
    asyncio.run(async_start_agent_event_registration(
        _FakeHass(), entry, api, {"stair_light": {"supported": True}}, _FakeConnectionState(),
    ))

    events = api.subscription_calls[0][2]
    assert {"stair_light.activated", "stair_light.released"} <= set(events)
    assert ("stair_light.retriggered" in events) is bool(seconds)


def test_metric_subscription_is_skipped_until_metric_entity_is_enabled() -> None:
    api = _FakeApi([], subscriptions=[])
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    original_active_events = events_module._active_events_for_capabilities
    events_module._active_events_for_capabilities = lambda *args: []

    try:
        asyncio.run(
            async_start_agent_event_registration(
                hass,
                _FakeEntry(),  # type: ignore[arg-type]
                api,
                {"system_metrics": {"supported": True}},
                _FakeConnectionState(),
            )
        )
    finally:
        events_module._active_events_for_capabilities = original_active_events

    assert api.list_calls == 1
    assert api.subscription_calls == []
    assert api.delete_calls == []


def test_event_registration_removes_stale_subscriptions_when_no_events_are_active() -> None:
    api = _FakeApi(
        [],
        subscriptions=[
            {
                "id": "old-current-token-sub",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            },
            {
                "id": "old-rotated-token-sub",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("rotated-token"),
                "events": ["agent.restarted"],
            },
            {
                "id": "other-sub",
                "callback_url": "http://localhost:8123/webhook/other",
                "token_fingerprint": event_token_fingerprint("event-token"),
                "events": ["agent.restarted"],
            },
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    original_active_events = events_module._active_events_for_capabilities
    events_module._active_events_for_capabilities = lambda *args: []
    try:
        asyncio.run(
            async_start_agent_event_registration(
                hass,
                _FakeEntry(),  # type: ignore[arg-type]
                api,
                {},
                _FakeConnectionState(),
            )
        )
    finally:
        events_module._active_events_for_capabilities = original_active_events

    assert api.subscription_calls == []
    assert api.delete_calls == ["old-current-token-sub", "old-rotated-token-sub"]
    assert _active_scheduled_delays() == []


def test_event_registration_recomputes_when_entity_registry_changes() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscription_lists=[
            [],
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    active_event_sets = [["agent.restarted"], []]
    original_active_events = events_module._active_events_for_capabilities
    events_module._active_events_for_capabilities = lambda *args: active_event_sets.pop(0)
    try:
        async def run() -> None:
            unregister = await async_start_agent_event_registration(
                hass,
                _FakeEntry(),  # type: ignore[arg-type]
                api,
                {},
                _FakeConnectionState(),
            )
            await asyncio.sleep(0)
            assert unregister is not None
            hass.bus.fire("entity_registry_updated")
            refresh_calls = [
                call
                for call in fake_scheduler.calls
                if call.delay == events_module._ENTITY_REGISTRY_REFRESH_SECONDS
            ]
            assert len(refresh_calls) == 1
            await refresh_calls[0].callback()
            await asyncio.sleep(0)
            unregister()

        asyncio.run(run())
    finally:
        events_module._active_events_for_capabilities = original_active_events

    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]
    assert api.delete_calls == ["sub-a"]


def test_event_registration_ignores_unrelated_entity_registry_changes() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscription_lists=[
            [],
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()
    active_event_sets = [["agent.restarted"], []]
    original_active_events = events_module._active_events_for_capabilities
    events_module._active_events_for_capabilities = lambda *args: active_event_sets.pop(0)
    try:
        async def run() -> None:
            unregister = await async_start_agent_event_registration(
                hass,
                _FakeEntry(),  # type: ignore[arg-type]
                api,
                {},
                _FakeConnectionState(),
            )
            await asyncio.sleep(0)
            assert unregister is not None
            hass.bus.fire(
                "entity_registry_updated",
                {"platform": "other_domain", "config_entry_id": "other-entry"},
            )
            assert not [
                call
                for call in fake_scheduler.calls
                if call.delay == events_module._ENTITY_REGISTRY_REFRESH_SECONDS
                and not call.canceled
            ]
            hass.bus.fire(
                "entity_registry_updated",
                {"platform": "bticino_c300x", "config_entry_id": "entry-1"},
            )
            refresh_calls = [
                call
                for call in fake_scheduler.calls
                if call.delay == events_module._ENTITY_REGISTRY_REFRESH_SECONDS
                and not call.canceled
            ]
            assert len(refresh_calls) == 1
            await refresh_calls[0].callback()
            await asyncio.sleep(0)
            unregister()

        asyncio.run(run())
    finally:
        events_module._active_events_for_capabilities = original_active_events

    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]


def test_async_start_agent_event_registration_updates_token_mismatch() -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscriptions=[
            {
                "id": "old-sub",
                "callback_url": "http://localhost:8123/webhook/event-hook",
                "token_fingerprint": event_token_fingerprint("old-event-token"),
                "events": ["agent.restarted"],
            }
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    asyncio.run(
        async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            _FakeConnectionState(),
        )
    )

    assert api.subscription_calls == [
        ("http://localhost:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]


def test_async_start_agent_event_registration_reconnects_with_backoff(caplog) -> None:
    api = _FakeApi([RuntimeError("down"), {"subscription": {"id": "sub-ok"}}])
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    connection_state = _FakeConnectionState()
    async def start() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)

    asyncio.run(start())
    assert connection_state.connection_state == "reconnecting"
    assert connection_state.last_reconnect_reason == "event_subscription_registration"
    assert connection_state.last_connection_error == "RuntimeError: down"
    assert "event registration failed (event_subscription_create): RuntimeError: down" in caplog.text
    assert "event-token" not in caplog.text
    assert connection_state.next_reconnect_delay_seconds == 30
    assert len(fake_scheduler.calls) == 2
    assert sorted(call.delay for call in fake_scheduler.calls) == [15, 30]

    retry_callback = fake_scheduler.calls[1].callback
    asyncio.run(retry_callback())
    asyncio.run(asyncio.sleep(0))

    assert connection_state.connection_state == "connected"
    assert connection_state.next_reconnect_delay_seconds is None


def test_event_registration_waits_for_offline_agent_before_reusing_subscription(caplog) -> None:
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscription_lists=[
            RuntimeError("agent offline"),
            [
                {
                    "id": "sub-a",
                    "callback_url": "http://localhost:8123/webhook/event-hook",
                    "token_fingerprint": event_token_fingerprint("event-token"),
                    "events": ["agent.restarted"],
                }
            ],
        ],
    )
    hass = _FakeHass()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    connection_state = _FakeConnectionState()

    async def start() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)

    asyncio.run(start())

    assert api.list_calls == 1
    assert api.subscription_calls == []
    assert connection_state.connection_state == "reconnecting"
    assert "event registration failed (event_subscription_list): RuntimeError: agent offline" in caplog.text
    assert "event-token" not in caplog.text

    retry_callback = fake_scheduler.calls[1].callback
    asyncio.run(retry_callback())
    asyncio.run(asyncio.sleep(0))

    assert api.list_calls == 2
    assert api.subscription_calls == []
    assert connection_state.connection_state == "connected"


def test_event_registration_persists_subscription_on_unload() -> None:
    api = _FakeApi([{"subscription": {"id": "sub-leak"}}])
    hass = _FakeHass()
    connection_state = _FakeConnectionState()
    fake_dispatcher.signals.clear()
    fake_scheduler.reset()

    async def run_unload() -> None:
        unregister = await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            {},
            connection_state,
        )
        await asyncio.sleep(0)
        assert unregister is not None
        unregister()
        await asyncio.sleep(0)
        if hass.async_tasks:
            await asyncio.gather(*hass.async_tasks, return_exceptions=True)

    asyncio.run(run_unload())
    assert not any(call.delay for call in fake_scheduler.calls if not call.canceled)
    assert api.delete_calls == []


def test_unload_cancels_inflight_timer_registration(monkeypatch) -> None:
    async def run() -> None:
        api = _FakeApi([{"subscription": {"id": "sub-timer"}}])
        hass = _FakeHass()
        fake_scheduler.reset()
        unregister = await async_start_agent_event_registration(
            hass, _FakeEntry(), api, {}, _FakeConnectionState(),
        )
        await _drain_hass_tasks(hass)
        renewal = next(call for call in fake_scheduler.calls if not call.canceled)
        started = asyncio.Event()
        released = asyncio.Event()

        async def hold_list():
            started.set()
            await released.wait()
            return []

        monkeypatch.setattr(api, "async_list_event_subscriptions", hold_list)
        task = asyncio.create_task(renewal.callback())
        await started.wait()
        calls = len(api.subscription_calls)
        unregister()
        await asyncio.sleep(0)
        try:
            assert task.cancelled(), "The timer registration survived unload"
            assert len(api.subscription_calls) == calls
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())


def test_rediscovery_of_an_entry_set_up_offline_reloads_it_and_keeps_the_recovery() -> None:
    """The recovery timer is what sets such an entry up; a registration must not replace it."""

    reloads: list[str] = []
    cancelled: list[bool] = []
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_schedule_reload=reloads.append)
    )
    entry = _FakeEntry()
    entry.runtime_data = types.SimpleNamespace(
        api=object(),
        capabilities={},
        agent_info={"capabilities": {}, "offline_error": "timeout"},
        connection_state=_FakeConnectionState(),
        resources=C300XRuntimeResources(
            unregister_event_registration=lambda: cancelled.append(True)
        ),
    )

    assert async_request_agent_event_registration(hass, entry) is True  # type: ignore[arg-type]

    assert reloads == [entry.entry_id]
    assert cancelled == []
    assert entry.runtime_data.resources.unregister_event_registration is not None


def test_registry_filter_looks_the_entity_up_because_the_event_names_only_the_entity() -> None:
    """Home Assistant sends action, entity_id and changes; no platform, no entry id."""

    registered = {
        "light.kitchen": types.SimpleNamespace(platform="hue", config_entry_id="hue-1"),
        "switch.c300x_other": types.SimpleNamespace(
            platform="bticino_c300x", config_entry_id="other-entry"
        ),
        "switch.c300x_mine": types.SimpleNamespace(
            platform="bticino_c300x", config_entry_id="entry-1"
        ),
    }
    hass = _FakeHass()
    hass.entity_registry = types.SimpleNamespace(async_get=registered.get)
    entry = _FakeEntry()

    def affects(entity_id: str, action: str = "update") -> bool:
        event = types.SimpleNamespace(
            data={"action": action, "entity_id": entity_id, "changes": {"name": "x"}}
        )
        return events_module._entity_registry_update_affects_entry(hass, event, entry)  # type: ignore[arg-type]

    assert affects("light.kitchen") is False
    assert affects("switch.c300x_other") is False
    assert affects("switch.c300x_mine") is True
    # A removed entity is no longer registered and cannot be ruled out.
    assert affects("switch.gone", "remove") is True


class _TlsApi(_FakeApi):
    def __init__(self, responses: list[Any]) -> None:
        super().__init__(responses)
        self.configure_calls: list[bool] = []
        self.restart_calls: list[bool] = []
        self.active = False

    async def async_configure_callback_https(self, enabled: bool) -> dict[str, Any]:
        self.configure_calls.append(enabled)
        return {"https_callbacks_configured": enabled}

    async def async_restart_agent(self, *, only_if_idle: bool) -> dict[str, Any]:
        self.restart_calls.append(only_if_idle)
        self.active = True
        return {}

    async def async_validate_setup(self) -> dict[str, Any]:
        return {"capabilities": _https_capabilities(configured=True, active=self.active)}


def _https_capabilities(*, configured: bool, active: bool) -> dict[str, Any]:
    return {
        "https_callbacks_configurable": True,
        "https_callbacks_configured": configured,
        "https_callbacks_enabled": active,
        "https_callbacks": active,
    }


def test_derived_https_internal_url_enables_agent_tls_without_an_override(
    monkeypatch,
) -> None:
    from homeassistant.components import webhook

    monkeypatch.setattr(
        webhook,
        "async_generate_url",
        lambda _hass, key, **_kwargs: f"https://ha.lan.example:8123/webhook/{key}",
    )
    api = _TlsApi([{"subscription": {"id": "sub-a"}}])
    hass = _FakeHass()
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            _https_capabilities(configured=False, active=False),
            _FakeConnectionState(),
        )
        await _drain_hass_tasks(hass)
        assert api.subscription_calls == []
        retry = _active_scheduled_calls(events_module._REGISTRATION_RETRY_SECONDS)
        assert len(retry) == 1
        await retry[0].callback()

    asyncio.run(_run())

    assert api.configure_calls == [True]
    assert api.restart_calls == [True]
    assert api.subscription_calls == [
        ("https://ha.lan.example:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]


def _delivery(ok: bool, error: str) -> dict[str, Any]:
    return {
        "id": "sub-a",
        "callback_url": "https://ha.lan.example:8123/webhook/event-hook",
        "token_fingerprint": event_token_fingerprint("event-token"),
        "events": ["agent.restarted"],
        "last_delivery": {"ok": ok, "event_type": "system.metrics_changed",
                          "delivered_at": "", "http_status": 0, "error": error},
    }


def test_renewal_reports_an_untrusted_certificate_while_the_agent_does(
    monkeypatch,
) -> None:
    from homeassistant.components import webhook

    monkeypatch.setattr(
        webhook,
        "async_generate_url",
        lambda _hass, key, **_kwargs: f"https://ha.lan.example:8123/webhook/{key}",
    )
    api = _FakeApi(
        [],
        subscription_lists=[
            [_delivery(False, "https_certificate_invalid")],
            [_delivery(False, "https_certificate_invalid")],
            [_delivery(True, "")],
            [_delivery(False, "")],
        ],
    )
    hass = _FakeHass()
    state = _FakeConnectionState()
    seen: list[str | None] = []
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            _https_capabilities(configured=True, active=True),
            state,
        )
        await _drain_hass_tasks(hass)
        seen.append(state.event_subscription_delivery_error)
        for _ in range(3):
            renewal = _active_scheduled_calls(events_module._SUBSCRIPTION_REFRESH_SECONDS)
            assert len(renewal) == 1
            await renewal[0].callback()
            seen.append(state.event_subscription_delivery_error)

    asyncio.run(_run())

    assert api.subscription_calls == []
    # A subscription that has not delivered yet is unknown, not rejected.
    assert seen == ["https_certificate_invalid", "https_certificate_invalid", None, None]


def test_new_https_subscription_clears_a_rejected_certificate_at_once(
    monkeypatch,
) -> None:
    from homeassistant.components import webhook

    monkeypatch.setattr(
        webhook,
        "async_generate_url",
        lambda _hass, key, **_kwargs: f"https://ha-new.lan.example:8123/webhook/{key}",
    )
    # The old host's subscription still reports the rejected certificate.
    api = _FakeApi(
        [{"subscription": {"id": "sub-b"}}],
        subscriptions=[_delivery(False, "https_certificate_invalid")],
    )
    hass = _FakeHass()
    state = _FakeConnectionState(event_subscription_delivery_error="https_certificate_invalid")
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            _https_capabilities(configured=True, active=True),
            state,
        )
        await _drain_hass_tasks(hass)

    asyncio.run(_run())

    assert [call[0] for call in api.subscription_calls] == [
        "https://ha-new.lan.example:8123/webhook/event-hook"
    ]
    assert state.event_subscription_delivery_error is None


def test_https_only_home_assistant_without_a_host_name_keeps_the_agent_callback(
    monkeypatch,
) -> None:
    from homeassistant.components import webhook
    from homeassistant.helpers.network import NoURLAvailableError

    internal: list[str] = []

    def generate(_hass: Any, key: str, **_kwargs: Any) -> str:
        if not internal:
            raise NoURLAvailableError
        return f"{internal[0]}/webhook/{key}"

    monkeypatch.setattr(webhook, "async_generate_url", generate)
    api = _TlsApi([{"subscription": {"id": "sub-a"}}])
    hass = _FakeHass()
    hass.config = types.SimpleNamespace(  # type: ignore[attr-defined]
        external_url=None, api=types.SimpleNamespace(use_ssl=True, port=8123)
    )
    state = _FakeConnectionState()
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            _https_capabilities(configured=False, active=False),
            state,
        )
        await _drain_hass_tasks(hass)
        # Event delivery alone fails: the agent answers and stays available.
        assert state.event_subscription_no_local_address is True
        assert state.available is True and state.connection_state == "connected"
        assert state.next_reconnect_delay_seconds is None
        assert _active_scheduled_delays() == [events_module._SUBSCRIPTION_REFRESH_SECONDS]
        assert api.list_calls == 1
        assert api.configure_calls == [] and api.restart_calls == []
        assert api.subscription_calls == []
        internal.append("https://ha.lan.example:8123")
        renewal = _active_scheduled_calls(events_module._SUBSCRIPTION_REFRESH_SECONDS)
        await renewal[0].callback()
        retry = _active_scheduled_calls(events_module._REGISTRATION_RETRY_SECONDS)
        assert len(retry) == 1
        await retry[0].callback()

    asyncio.run(_run())

    assert state.event_subscription_no_local_address is False
    assert api.configure_calls == [True]
    assert api.subscription_calls == [
        ("https://ha.lan.example:8123/webhook/event-hook", "event-token", ["agent.restarted"]),
    ]


def test_missing_local_address_replaces_the_https_delivery_issues(monkeypatch) -> None:
    from homeassistant.components import webhook
    from homeassistant.helpers.network import NoURLAvailableError

    from custom_components.bticino_c300x import repair_issues
    from custom_components.bticino_c300x.data import C300XConnectionState

    def generate(*_args: Any, **_kwargs: Any) -> str:
        raise NoURLAvailableError

    created: dict[str, Any] = {}
    monkeypatch.setattr(webhook, "async_generate_url", generate)
    monkeypatch.setattr(
        repair_issues.ir, "async_create_issue", lambda **kw: created.__setitem__(kw["issue_id"], kw)
    )
    monkeypatch.setattr(
        repair_issues.ir, "async_delete_issue", lambda **kw: created.pop(kw["issue_id"], None)
    )
    hass = _FakeHass()
    hass.config = types.SimpleNamespace(  # type: ignore[attr-defined]
        external_url=None, api=types.SimpleNamespace(use_ssl=True, port=8123)
    )
    state = C300XConnectionState()
    state.mark_event_subscription_attempt(
        "https://ha.old.example:8123/webhook/event-hook", 1, None  # type: ignore[arg-type]
    )
    state.event_subscription_delivery_error = "https_certificate_invalid"
    entry = _FakeEntry()
    entry.runtime_data = types.SimpleNamespace(  # type: ignore[attr-defined]
        connection_state=state, capabilities={"https_callbacks": True},
    )
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass, entry, _TlsApi([]),  # type: ignore[arg-type]
            _https_capabilities(configured=True, active=True), state,
        )
        await _drain_hass_tasks(hass)

    asyncio.run(_run())
    for sync in (
        repair_issues._sync_callback_certificate_issue,
        repair_issues._sync_callback_unreachable_issue,
        repair_issues._sync_callback_address_issue,
    ):
        sync(hass, entry)  # type: ignore[arg-type]

    assert state.event_subscription_callback_scheme is None
    assert state.event_subscription_delivery_error is None
    issues = {issue_id.removesuffix("_entry-1") for issue_id in created}
    assert "callback_address_unavailable" in issues
    assert "callback_certificate_untrusted" not in issues
    assert "callback_https_unreachable" not in issues


def test_a_subscription_created_now_ignores_an_earlier_one_with_its_id(monkeypatch) -> None:
    """The agent may hand out an id again; the list read before ensure shows the old one."""

    from homeassistant.components import webhook

    monkeypatch.setattr(
        webhook,
        "async_generate_url",
        lambda _hass, key, **_kwargs: f"https://ha-new.lan.example:8123/webhook/{key}",
    )
    api = _FakeApi(
        [{"subscription": {"id": "sub-a"}}],
        subscriptions=[_delivery(False, "https_certificate_invalid")],
    )
    hass = _FakeHass()
    state = _FakeConnectionState()
    fake_scheduler.reset()

    async def _run() -> None:
        await async_start_agent_event_registration(
            hass,
            _FakeEntry(),  # type: ignore[arg-type]
            api,
            _https_capabilities(configured=True, active=True),
            state,
        )
        await _drain_hass_tasks(hass)

    asyncio.run(_run())

    assert len(api.subscription_calls) == 1
    assert state.event_subscription_delivery_error is None


def test_every_registration_pass_names_the_live_cameras(monkeypatch) -> None:
    """The agent keeps the camera names in memory only: setup, reconnect and renewal send them."""

    passes: list[tuple[Any, Any]] = []

    async def named(hass: Any, entry: Any) -> None:
        passes.append((hass, entry))

    monkeypatch.setattr(events_module, "async_sync_live_cameras_safely", named)
    kept = {
        "id": "sub-new",
        "callback_url": "http://localhost:8123/webhook/event-hook",
        "token_fingerprint": event_token_fingerprint("event-token"),
        "events": ["agent.restarted"],
    }
    api = _FakeApi([{"subscription": {"id": "sub-new"}}], subscription_lists=[[], [kept]])
    hass = _FakeHass()
    entry = _FakeEntry()

    async def run() -> None:
        await async_start_agent_event_registration(
            hass, entry, api, {}, _FakeConnectionState(),  # type: ignore[arg-type]
        )
        await _drain_hass_tasks(hass)
        assert passes == [(hass, entry)]
        # The renewal is the pass that finds an agent that restarted unnoticed.
        (renewal,) = _active_scheduled_calls(events_module._SUBSCRIPTION_REFRESH_SECONDS)
        await renewal.callback()
        assert passes == [(hass, entry)] * 2

    asyncio.run(run())
