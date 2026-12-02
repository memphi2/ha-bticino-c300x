"""Resource ownership and diagnostic isolation without global HA stubs."""

import asyncio
from dataclasses import fields
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x import entry_locks
from custom_components.bticino_c300x.const import DATA_RUNTIME_ENTRIES, DOMAIN
from custom_components.bticino_c300x.data import (
    C300XRuntimeDiagnostics,
    C300XRuntimeResources,
)
from custom_components.bticino_c300x.runtime_manager import (
    cleanup_entry_runtime_resources,
)


@pytest.mark.parametrize("failing", ["cache", "expiry", "resources"])
def test_entry_cleanup_finishes_after_any_release_failure(failing):
    async def run():
        calls = []

        def release(name):
            calls.append(name)
            if name == failing:
                raise RuntimeError(f"synthetic {name} failure")

        task = asyncio.create_task(asyncio.Event().wait())
        runtime = SimpleNamespace(
            system_metrics_cache=SimpleNamespace(cancel=lambda: release("cache")),
            connection_state=SimpleNamespace(expire_unavailable=lambda: release("expiry")),
            resources=C300XRuntimeResources(
                unregister_webhook=lambda: release("resources"), startup_sync_task=task,
            ),
        )
        entry = SimpleNamespace(entry_id="cleanup-failure", runtime_data=runtime)
        entries = {entry.entry_id: runtime}
        hass = SimpleNamespace(data={DOMAIN: {DATA_RUNTIME_ENTRIES: entries}})
        entry_locks.entry_lock(entry.entry_id, "test")
        with pytest.raises(ExceptionGroup, match="Failed to clean up"):
            cleanup_entry_runtime_resources(hass, entry)
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        assert calls == ["cache", "expiry", "resources"]
        assert runtime.connection_state.expire_unavailable is None
        assert not runtime.display_bridge_alarm_notify_pending
        assert entries == {}
        assert not any(key[0] == entry.entry_id for key in entry_locks._locks)

    asyncio.run(run())


def test_entry_cleanup_closes_the_speaker_queue():
    """The queue belongs to the entry: unloading it ends the queue, not an entity."""
    calls = []
    runtime = SimpleNamespace(
        system_metrics_cache=None,
        connection_state=SimpleNamespace(expire_unavailable=None),
        resources=C300XRuntimeResources(),
        speaker_queue=SimpleNamespace(close=lambda: calls.append("closed")),
    )
    entry = SimpleNamespace(entry_id="cleanup-speaker", runtime_data=runtime)
    hass = SimpleNamespace(data={DOMAIN: {DATA_RUNTIME_ENTRIES: {entry.entry_id: runtime}}})

    cleanup_entry_runtime_resources(hass, entry)

    assert calls == ["closed"]


def test_runtime_resources_close_cancels_all_tasks_and_is_idempotent():
    async def run():
        calls = []
        blocker = asyncio.Event()
        task_names = [
            item.name
            for item in fields(C300XRuntimeResources)
            if item.name.endswith("_task")
        ]
        resources = C300XRuntimeResources(
            unregister_event_registration=lambda: calls.append("registration"),
            unregister_display_bridge_updates=lambda: calls.append("display"),
            unregister_event_webhook=lambda: calls.append("event-webhook"),
            unregister_webhook=lambda: calls.append("webhook"),
        )

        async def device_action():
            raise AssertionError("Disposal must not invoke device actions")

        resources.prepare_doorbell_video_stop = device_action
        resources.prepare_home_call_stop = device_action
        # A closer tells a camera's viewers they were taken over: disposal forgets it, never calls it.
        resources.fixed_view_closers[object()] = lambda reason: calls.append(f"closer:{reason}")
        resources.on_runtime_registration_created = device_action
        resources.display_bridge_registration_pending = True
        resources.pending_message_refreshes.add("memos")
        resources.on_demand_capture_active = True
        resources.media_session_count = lambda: 1
        resources.media_stop_counts["doorbell"] = 1
        tasks = []
        for name in task_names:
            task = asyncio.create_task(blocker.wait())
            setattr(resources, name, task)
            tasks.append(task)
        await asyncio.sleep(0)
        resources.close()
        resources.close()
        assert resources.closed is True
        await asyncio.gather(*tasks, return_exceptions=True)
        assert all(task.cancelled() for task in tasks)
        assert calls == ["registration", "display", "event-webhook", "webhook"]
        assert not resources.pending_message_refreshes
        assert not resources.media_stop_counts
        assert not resources.fixed_view_closers
        assert not resources.on_demand_capture_active
        assert not resources.display_bridge_registration_pending
        assert all(
            getattr(resources, item.name) is None
            for item in fields(resources)
            if item.name not in {"closed", "pending_message_refreshes", "media_stop_counts", "fixed_view_closers", "on_demand_capture_active", "display_bridge_registration_pending"}
        )

    asyncio.run(run())


def test_runtime_resources_close_continues_after_unsubscribe_failure():
    async def run():
        calls = []

        def fail():
            raise RuntimeError("synthetic unsubscribe error")

        task = asyncio.create_task(asyncio.Event().wait())
        resources = C300XRuntimeResources(
            unregister_event_registration=fail,
            unregister_webhook=lambda: calls.append("webhook"),
            startup_sync_task=task,
            pending_message_refreshes={"memos"},
            display_bridge_registration_pending=True,
            media_stop_counts={"home_call": 1},
            fixed_view_closers={object(): lambda reason: calls.append(f"closer:{reason}")},
        )
        with pytest.raises(ExceptionGroup) as error:
            resources.close()
        resources.close()
        await asyncio.gather(task, return_exceptions=True)
        assert resources.closed is True
        assert task.cancelled()
        assert calls == ["webhook"]
        assert len(error.value.exceptions) == 1
        assert isinstance(error.value.exceptions[0], RuntimeError)
        assert not resources.pending_message_refreshes
        assert not resources.media_stop_counts
        assert not resources.fixed_view_closers
        assert not resources.on_demand_capture_active
        assert not resources.display_bridge_registration_pending
        assert all(
            getattr(resources, item.name) is None
            for item in fields(resources)
            if item.name not in {"closed", "pending_message_refreshes", "media_stop_counts", "fixed_view_closers", "on_demand_capture_active", "display_bridge_registration_pending"}
        )

    asyncio.run(run())


def test_runtime_close_does_not_interrupt_capture_cancellation_cleanup():
    async def run():
        cleanup_started, release = asyncio.Event(), asyncio.Event()

        async def capture():
            try:
                await asyncio.Event().wait()
            finally:
                cleanup_started.set()
                await release.wait()

        task = asyncio.create_task(capture())
        resources = C300XRuntimeResources(ring_capture_task=task)
        await asyncio.sleep(0)
        task.cancel()
        await cleanup_started.wait()
        try:
            resources.close()
            assert task.cancelling() == 1
            assert not task.done()
            assert resources.ring_capture_task is None
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()

    asyncio.run(run())


def test_runtime_diagnostics_are_not_shared_between_entries():
    first = C300XRuntimeDiagnostics()
    second = C300XRuntimeDiagnostics()
    first.agent_diagnostics = {"agent_write_count": 2}
    first.display_bridge_diagnostics.last_error = "synthetic"
    assert second.agent_diagnostics == {}
    assert second.display_bridge_diagnostics.last_error is None
    assert not any(item.name.endswith("_task") for item in fields(first))
