"""Ring capture never cleans up a replacement runtime or an observed new call."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from test_on_demand_capture import _entry

from custom_components.bticino_c300x._api_normalize import normalize_doorbell_video
from custom_components.bticino_c300x.camera_media.session_lifecycle import (
    media_owner_stopping,
    media_stop_scope,
)
from custom_components.bticino_c300x.const import EVENT_AGENT_EVENT_RECEIVED
from custom_components.bticino_c300x.use_cases import ring_capture


@pytest.mark.parametrize(("requested_unit", "requested_call", "press", "accepted"), [
    ("20", None, None, False), ("21", "00000001-1", None, False),
    ("21", "00000001-2", 1, False), ("21", "00000001-2", 3, True),
])
def test_capture_keeps_the_selected_entrance_and_call(capture, requested_unit, requested_call, press, accepted):
    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api
    current = SimpleNamespace(
        call_id="00000001-2", kind="ring", state="ringing", unit="21", attribution="caller_frame", press_seq=3,
    )
    api.async_calls = AsyncMock(return_value=SimpleNamespace(current_call_id=current.call_id, calls=(current,)))

    async def act(*args):
        if args[-1] == "answer":
            status["bridge"].update(ring_answered=True, ring_audio_active=True)
        return {"ok": True}

    api.async_capture_ring_action = AsyncMock(side_effect=act)
    if not accepted:
        with pytest.raises(ServiceValidationError):
            asyncio.run(use_case.capture(unit_id=requested_unit, call_id=requested_call, press_seq=press))
        recording.assert_not_awaited()
        api.async_capture_ring_action.assert_not_awaited()
    else:
        asyncio.run(use_case.capture(unit_id=requested_unit, call_id=requested_call, press_seq=press))
        binding = recording.await_args.kwargs["binding"]
        assert (binding.call_id, binding.unit, binding.press_seq) == ("00000001-2", "21", 3)
        assert [awaited.args for awaited in api.async_capture_ring_action.await_args_list] == [
            ("00000001-2", "21", 3, "answer"), ("00000001-2", "21", 3, "hangup"),
        ]
    api.async_answer_doorbell_call.assert_not_awaited()
    api.async_hangup_doorbell_call.assert_not_awaited()


def test_station_capture_binds_the_call_even_without_a_caller_frame(capture):
    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api
    current = SimpleNamespace(
        call_id="00000001-2", kind="ring", state="ringing", unit=None, attribution="pending", press_seq=1,
    )
    api.async_calls = AsyncMock(return_value=SimpleNamespace(current_call_id=current.call_id, calls=(current,)))

    async def act(*args):
        if args[-1] == "answer":
            status["bridge"].update(ring_answered=True, ring_audio_active=True)
        return {"ok": True}

    api.async_capture_ring_action = AsyncMock(side_effect=act)
    asyncio.run(use_case.capture(call_id=current.call_id))
    bound = recording.await_args.kwargs["binding"]
    assert (bound.call_id, bound.unit, bound.press_seq) == (current.call_id, None, 1)
    assert [a.args for a in api.async_capture_ring_action.await_args_list] == [
        (current.call_id, None, 1, "answer"), (current.call_id, None, 1, "hangup"),
    ]


class _Bus:
    def __init__(self):
        self.listeners = []

    def async_listen(self, event_type, callback):
        assert event_type == EVENT_AGENT_EVENT_RECEIVED
        self.listeners.append(callback)
        return lambda: self.listeners.remove(callback)

    def fire(self, entry_id, event_type, **fields):
        for callback in tuple(self.listeners):
            callback(SimpleNamespace(data={"entry_id": entry_id, "event_type": event_type, **fields}))


@pytest.fixture
def capture(monkeypatch):
    status = {
        "media_owner": "ring", "last_media_started_at": "2026-11-14T12:00:00Z",
        "bridge": {"media_owner": "ring", "clients": 0, "ring_call_active": True,
                   "audio_level": {"door_level_db": 0, "fine_gain_db": 0}},
    }
    entry = _entry(status)
    api = entry.runtime_data.api

    async def answer():
        status["bridge"].update(ring_answered=True, ring_audio_active=True)

    api.async_answer_doorbell_call = AsyncMock(side_effect=answer)
    api.async_hangup_doorbell_call = AsyncMock()
    entry.runtime_data.resources.prepare_doorbell_video_stop = AsyncMock()
    recording = AsyncMock(return_value={"capture_id": "test"})
    monkeypatch.setattr(ring_capture, "async_capture_doorbell_ring_call", recording)
    hass = SimpleNamespace(bus=_Bus())
    return ring_capture.RingCaptureUseCase(hass, entry), entry, hass.bus, recording, status


@pytest.mark.parametrize("event", ["call_ended", "doorbell_media_closed"])
def test_closing_a_view_preserves_the_ring_capture(capture, event):
    use_case, entry, bus, recording, _ = capture

    async def record(*args, **kwargs):
        bus.fire(entry.entry_id, event, data={"kind": "view"})
        await asyncio.sleep(0)
        return {"capture_id": "test"}

    recording.side_effect = record
    asyncio.run(use_case.capture())
    entry.runtime_data.api.async_hangup_doorbell_call.assert_awaited_once()


@pytest.mark.parametrize("outcome", ["ha", "display", "new_press", "refused", "cancel", "cancel_display", "cancel_media"])
def test_uncertain_capture_answer_stays_bound_to_the_same_press(capture, outcome):
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api
    call = SimpleNamespace(
        call_id="00000001-2", kind="ring", state="ringing", unit="21", attribution="caller_frame", press_seq=3,
    )
    api.async_calls = AsyncMock(return_value=SimpleNamespace(current_call_id=call.call_id, calls=(call,)))

    async def act(*args):
        if args[-1] == "answer":
            call.state = "answered"
            call.answered_by = "display" if outcome in ("display", "cancel_display") else "ha"
            if outcome == "new_press":
                call.press_seq += 1
            status["bridge"].update(ring_answered=True, ring_audio_active=True)
            if outcome == "cancel_media":
                api.async_doorbell_video_status.side_effect = [asyncio.CancelledError(), status, status, status]
                return
            if outcome.startswith("cancel"):
                raise asyncio.CancelledError
            raise C300XAgentApiConnectionError("answer", http_status=409 if outcome == "refused" else None)

    api.async_capture_ring_action = AsyncMock(side_effect=act)
    work = use_case.capture(call_id=call.call_id, unit_id="21", press_seq=3)
    if outcome.startswith("cancel"):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(work)
        recording.assert_not_awaited()
        expected = ["answer", "hangup"] if outcome != "cancel_display" else ["answer"]
        assert [c.args[-1] for c in api.async_capture_ring_action.await_args_list] == expected
    elif outcome == "ha":
        asyncio.run(work)
        recording.assert_awaited_once()
        assert api.async_capture_ring_action.await_args.args == (call.call_id, "21", 3, "hangup")
    else:
        with pytest.raises(HomeAssistantError):
            asyncio.run(work)
        recording.assert_not_awaited()
        api.async_capture_ring_action.assert_awaited_once_with(call.call_id, "21", 3, "answer")
    api.async_hangup_doorbell_call.assert_not_awaited()


@pytest.mark.parametrize("changed", [False, True])
def test_unscoped_capture_recovers_after_the_media_clock_restarts(capture, changed):
    from custom_components.bticino_c300x.call_registry import C300XCallRegistry

    use_case, entry, _, recording, status = capture
    runtime = entry.runtime_data
    runtime.calls = C300XCallRegistry()
    call_id = "00000001-2"
    runtime.calls.apply_event("doorbell_pressed", {"call_id": call_id, "press_seq": 1})
    current = SimpleNamespace(
        call_id=call_id, kind="ring", state="answered", answered_by="ha", press_seq=2 if changed else 1,
    )
    api = runtime.api
    api.async_calls = AsyncMock(return_value=SimpleNamespace(current_call_id=call_id, calls=(current,)))
    api.async_capture_ring_action = AsyncMock()

    async def answer():
        status["bridge"].update(ring_answered=True, ring_audio_active=True)
        status["last_media_started_at"] = "2026-11-14T12:00:05Z"
        raise TimeoutError

    api.async_answer_doorbell_call.side_effect = answer
    if changed:
        with pytest.raises(HomeAssistantError):
            asyncio.run(use_case.capture())
        recording.assert_not_awaited()
        api.async_capture_ring_action.assert_not_awaited()
    else:
        asyncio.run(use_case.capture())
        recording.assert_awaited_once()
        api.async_capture_ring_action.assert_awaited_once_with(call_id, None, 1, "hangup")
    api.async_hangup_doorbell_call.assert_not_awaited()


@pytest.mark.parametrize("received", [True, False])
def test_lost_answer_response_requires_positive_media_evidence(capture, received):
    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api

    async def answer():
        if received:
            status["bridge"].update(ring_answered=True, ring_audio_active=True)
        raise TimeoutError

    api.async_answer_doorbell_call.side_effect = answer
    if received:
        asyncio.run(use_case.capture())
        recording.assert_awaited_once()
        api.async_hangup_doorbell_call.assert_awaited_once()
    else:
        with pytest.raises(HomeAssistantError):
            asyncio.run(use_case.capture())
        recording.assert_not_awaited()
        api.async_hangup_doorbell_call.assert_not_awaited()
    api.async_answer_doorbell_call.assert_awaited_once()


@pytest.mark.parametrize("unload", [False, True])
def test_replaced_runtime_is_never_cleaned_up(capture, unload):
    use_case, entry, bus, recording, _ = capture

    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        old = entry.runtime_data
        new = _entry().runtime_data
        new.resources.prepare_doorbell_video_stop = AsyncMock()

        async def record(*args, **kwargs):
            started.set()
            await release.wait()

        recording.side_effect = record
        task = asyncio.create_task(use_case.capture())
        await started.wait()
        assert old.resources.ring_capture_task is task
        if unload:
            old.resources.close()
        entry.runtime_data = new
        release.set()
        if unload:
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        old.api.async_hangup_doorbell_call.assert_not_awaited()
        new.api.async_hangup_doorbell_call.assert_not_awaited()
        new.resources.prepare_doorbell_video_stop.assert_not_awaited()
        assert old.resources.ring_capture_task is None
        assert bus.listeners == []

    asyncio.run(run())


def test_replacement_during_prepare_does_not_hang_up_either_runtime(capture):
    use_case, entry, bus, _, _ = capture
    old = entry.runtime_data
    new = _entry().runtime_data

    async def replace():
        entry.runtime_data = new

    old.resources.prepare_doorbell_video_stop.side_effect = replace
    asyncio.run(use_case.capture())
    old.api.async_hangup_doorbell_call.assert_not_awaited()
    new.api.async_hangup_doorbell_call.assert_not_awaited()
    assert old.resources.ring_capture_task is None
    assert bus.listeners == []


def test_replacement_during_answer_status_does_not_answer_new_runtime(capture):
    use_case, entry, _, recording, status = capture
    old = entry.runtime_data
    new = _entry().runtime_data
    reads = 0

    async def read():
        nonlocal reads
        reads += 1
        if reads == 2:
            entry.runtime_data = new
        return status

    old.api.async_doorbell_video_status.side_effect = read
    with pytest.raises(HomeAssistantError, match="reloaded"):
        asyncio.run(use_case.capture())
    old.api.async_answer_doorbell_call.assert_not_awaited()
    new.api.async_answer_doorbell_call.assert_not_awaited()
    recording.assert_not_awaited()


@pytest.mark.parametrize("event", [
    "doorbell_pressed", "doorbell_media_closed", "call_ended",
    "home_call_started", "agent_restarted",
])
def test_call_transition_in_same_runtime_cancels_without_hangup(capture, event):
    use_case, entry, bus, recording, _ = capture
    runtime = entry.runtime_data

    async def record(*args, **kwargs):
        bus.fire(entry.entry_id, event)
        await asyncio.sleep(0)

    recording.side_effect = record
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(use_case.capture())
    runtime.api.async_hangup_doorbell_call.assert_not_awaited()
    runtime.resources.prepare_doorbell_video_stop.assert_not_awaited()
    assert runtime.resources.ring_capture_task is None
    assert bus.listeners == []


@pytest.mark.parametrize("during_prepare", [False, True])
@pytest.mark.parametrize("changed", ["timestamp", "idle", "unknown", "status_error"])
def test_ambiguous_or_replaced_call_status_prevents_hangup(capture, changed, during_prepare):
    use_case, entry, _, recording, status = capture
    runtime = entry.runtime_data

    async def change(*args, **kwargs):
        if changed == "timestamp":
            status["last_media_started_at"] = "2026-11-14T12:00:01Z"
        elif changed == "idle":
            status["media_owner"] = "idle"
        elif changed == "unknown":
            status.pop("last_media_started_at")
        else:
            runtime.api.async_doorbell_video_status.side_effect = RuntimeError("offline")

    if during_prepare:
        runtime.resources.prepare_doorbell_video_stop.side_effect = change
    else:
        recording.side_effect = change
    asyncio.run(use_case.capture())
    runtime.api.async_hangup_doorbell_call.assert_not_awaited()
    if not during_prepare:
        runtime.resources.prepare_doorbell_video_stop.assert_not_awaited()


@pytest.mark.parametrize("during_prepare", [False, True])
@pytest.mark.parametrize("clients", [1, 2, "missing", None])
def test_clients_left_on_the_call_do_not_keep_it_open(capture, clients, during_prepare):
    """A preview that stays attached, or a count the agent does not give, is no reason to leave the call answered."""
    use_case, entry, bus, recording, status = capture
    runtime = entry.runtime_data

    async def change(*args, **kwargs):
        if clients == "missing":
            status["bridge"].pop("clients")
        else:
            status["bridge"]["clients"] = clients
        return {"capture_id": "test"}

    if during_prepare:
        runtime.resources.prepare_doorbell_video_stop.side_effect = change
    else:
        recording.side_effect = change

    assert asyncio.run(use_case.capture()) == {"capture_id": "test"}
    runtime.api.async_hangup_doorbell_call.assert_awaited_once()
    runtime.resources.prepare_doorbell_video_stop.assert_awaited_once()
    assert runtime.resources.ring_capture_task is None
    assert not media_owner_stopping(runtime.resources, "doorbell")
    assert bus.listeners == []


def _watch(status, clients, entrance=0):
    """clients on the station's picture path, entrance on the ring's entrance preview until the answer."""
    answered = bool(status["bridge"].get("ring_answered"))
    status["bridge"].update(
        clients=clients + (0 if answered else entrance), ring_preview_clients=0 if answered else entrance,
        max_clients=3, ring_media_active=True, ring_preview_sharing=not answered,
    )


@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize(("clients", "entrance"), [(1, 0), (2, 0), (2, 1), (1, 2)])
def test_sound_capture_answers_beside_the_previews_and_hangs_up(capture, clients, entrance, bound):
    """A card and the dashboard renderer watch the ring: the capture is one more client of the answered call.

    An entrance card's preview takes none of the call's places: the agent retires it at the answer.
    """
    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api
    _watch(status, clients, entrance)
    original_answer = api.async_answer_doorbell_call.side_effect

    async def answer():
        await original_answer()
        _watch(status, clients, entrance)

    async def act(*args):
        if args[-1] == "answer":
            await answer()
        return {"ok": True}

    api.async_answer_doorbell_call.side_effect = answer
    options = {}
    if bound:
        current = SimpleNamespace(
            call_id="00000001-2", kind="ring", state="ringing", unit="21", attribution="caller_frame", press_seq=1,
        )
        api.async_calls = AsyncMock(return_value=SimpleNamespace(current_call_id=current.call_id, calls=(current,)))
        api.async_capture_ring_action = AsyncMock(side_effect=act)
        options = {"call_id": current.call_id}

    assert asyncio.run(use_case.capture(**options)) == {"capture_id": "test"}
    assert recording.await_args.kwargs["own_answer"] is True
    assert status["bridge"]["clients"] == clients and not status["bridge"]["ring_preview_sharing"]
    if bound:
        assert [a.args[-1] for a in api.async_capture_ring_action.await_args_list] == ["answer", "hangup"]
        api.async_hangup_doorbell_call.assert_not_awaited()
    else:
        api.async_hangup_doorbell_call.assert_awaited_once()


@pytest.mark.parametrize(("clients", "talk_sessions", "options", "message"), [
    (3, 0, {}, "ring_capture_no_place"),
    (1, 1, {}, "ring_capture_call_in_use"),
    (2, 1, {}, "ring_capture_call_in_use"),
    (3, 1, {}, "ring_capture_call_in_use"),
    (1, 0, {"include_audio": False, "announcement_path": "/media/c300x/announce.wav"},
     "ring_capture_announcement_watched"),
    (3, 0, {"include_audio": False}, "ring_capture_no_place"),
])
def test_capture_that_could_not_record_the_answered_call_leaves_the_ring(
    capture, clients, talk_sessions, options, message,
):
    """No client left, someone in the call, or a picture path the answered call does not share: said before the

    answer, each with the message that names it.
    """
    use_case, entry, bus, recording, status = capture
    runtime = entry.runtime_data
    _watch(status, clients)
    runtime.resources.media_talk_session_count = lambda: talk_sessions

    with pytest.raises(ServiceValidationError) as err:
        asyncio.run(use_case.capture(**options))
    assert err.value.translation_key == message
    assert err.value.translation_placeholders["model"]
    # The reason stays readable for logs and tests.
    assert str(err.value.__cause__).startswith("C300X ring capture busy: ")
    runtime.api.async_answer_doorbell_call.assert_not_awaited()
    runtime.api.async_hangup_doorbell_call.assert_not_awaited()
    recording.assert_not_awaited()
    assert runtime.resources.media_stop_counts == {}
    assert bus.listeners == []


@pytest.mark.parametrize("options", [{}, {"include_audio": False}])
def test_a_watched_call_that_is_answered_already_is_named_as_that(capture, options):
    use_case, entry, _, recording, status = capture
    status["bridge"]["ring_answered"] = True
    _watch(status, 1)
    with pytest.raises(ServiceValidationError) as err:
        asyncio.run(use_case.capture(**options))
    assert err.value.translation_key == "ring_capture_call_answered"
    recording.assert_not_awaited()
    entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()


def test_a_second_capture_is_told_that_one_runs(capture):
    use_case, entry, _, recording, _ = capture

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def record(*args, **kwargs):
            started.set()
            await release.wait()
            return {"capture_id": "test"}

        recording.side_effect = record
        first = asyncio.create_task(use_case.capture())
        await started.wait()
        with pytest.raises(ServiceValidationError) as err:
            await use_case.capture()
        release.set()
        await first
        return err.value.translation_key

    assert asyncio.run(run()) == "ring_capture_busy"


def test_unclaimed_answered_call_is_not_recorded_as_the_captures_own(capture):
    """A call someone else answered is not shared on the capture's own terms."""
    use_case, entry, _, recording, status = capture
    status["bridge"]["ring_answered"] = True
    asyncio.run(use_case.capture())
    assert recording.await_args.kwargs["own_answer"] is False
    entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
    entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()


@pytest.mark.parametrize("missing", ["timestamp", "event_bus"])
def test_missing_call_ownership_evidence_skips_automatic_hangup(capture, missing):
    use_case, entry, _, _, status = capture
    if missing == "timestamp":
        status.pop("last_media_started_at")
    else:
        use_case._hass = SimpleNamespace()
    asyncio.run(use_case.capture())
    entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()
    entry.runtime_data.resources.prepare_doorbell_video_stop.assert_not_awaited()


@pytest.mark.parametrize("answering", [False, True])
def test_capture_does_not_claim_previously_answered_call(capture, answering):
    use_case, entry, _, _, status = capture
    reads = 0

    async def read():
        nonlocal reads
        reads += 1
        if answering and reads < 3:
            status["bridge"]["ring_answer_requested"] = True
        else:
            status["bridge"]["ring_answered"] = True
        return status

    entry.runtime_data.api.async_doorbell_video_status.side_effect = read
    asyncio.run(use_case.capture())
    entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
    entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()


def test_caller_cancellation_cleans_up_only_owned_call(capture):
    use_case, entry, bus, recording, _ = capture
    runtime = entry.runtime_data

    async def run():
        started = asyncio.Event()

        async def record(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        recording.side_effect = record
        task = asyncio.create_task(use_case.capture())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        runtime.api.async_hangup_doorbell_call.assert_awaited_once()
        assert runtime.resources.ring_capture_task is None
        assert bus.listeners == []

    asyncio.run(run())


def test_other_entry_and_unrelated_events_preserve_owned_cleanup(capture):
    use_case, entry, bus, recording, _ = capture

    async def record(*args, **kwargs):
        bus.fire("other-entry", "doorbell_pressed")
        bus.fire(entry.entry_id, "system_metrics_changed")
        await asyncio.sleep(0)

    recording.side_effect = record
    asyncio.run(use_case.capture())
    entry.runtime_data.api.async_hangup_doorbell_call.assert_awaited_once()
    assert bus.listeners == []


def test_call_guard_uses_real_normalized_status_bridge_timestamp(capture):
    use_case, entry, _, _, status = capture
    status["bridge"]["last_media_started_at"] = status.pop("last_media_started_at")
    entry.runtime_data.api.async_doorbell_video_status.side_effect = (
        lambda: normalize_doorbell_video(status)
    )
    asyncio.run(use_case.capture())
    entry.runtime_data.api.async_hangup_doorbell_call.assert_awaited_once()


def test_own_hangup_end_event_does_not_cancel_successful_capture(capture):
    use_case, entry, bus, _, _ = capture

    async def hangup():
        bus.fire(entry.entry_id, "doorbell_media_closed")
        await asyncio.sleep(0)

    entry.runtime_data.api.async_hangup_doorbell_call.side_effect = hangup
    assert asyncio.run(use_case.capture()) == {"capture_id": "test"}
    assert bus.listeners == []


@pytest.mark.parametrize("stage", ["fresh_status", "after_gain"])
@pytest.mark.parametrize("consumer", ["native", "local_offer"])
def test_new_client_before_answer_rejects_without_answer_or_cleanup(capture, monkeypatch, stage, consumer):
    """A client on a path the agent names no room for, or a card that opens or talks."""
    use_case, entry, bus, recording, status = capture
    runtime = entry.runtime_data
    reads = 0
    local_sessions = 0
    runtime.resources.media_talk_session_count = lambda: local_sessions

    def connect():
        nonlocal local_sessions
        if consumer == "native":
            status["bridge"]["clients"] = 1
        else:
            local_sessions = 1

    async def read():
        nonlocal reads
        reads += 1
        if stage == "fresh_status" and reads == 2:
            connect()
        return status

    async def gain(*args, **kwargs):
        assert media_owner_stopping(runtime.resources, "doorbell")
        if stage == "after_gain":
            connect()

    gain_sync = AsyncMock(side_effect=gain)
    monkeypatch.setattr(ring_capture, "async_ensure_doorstation_audio_level", gain_sync)
    runtime.api.async_doorbell_video_status.side_effect = read
    with pytest.raises(ServiceValidationError) as err:
        asyncio.run(use_case.capture())
    assert err.value.translation_key == (
        "ring_capture_no_place" if consumer == "native" else "ring_capture_call_in_use"
    )
    runtime.api.async_answer_doorbell_call.assert_not_awaited()
    runtime.api.async_hangup_doorbell_call.assert_not_awaited()
    runtime.resources.prepare_doorbell_video_stop.assert_not_awaited()
    recording.assert_not_awaited()
    assert gain_sync.await_count == (stage == "after_gain")
    assert runtime.resources.ring_capture_task is None
    assert runtime.resources.media_stop_counts == {}
    assert bus.listeners == []


def test_answer_admission_remains_reserved_through_recording_and_cleanup(capture):
    use_case, entry, _, recording, _ = capture
    runtime = entry.runtime_data
    original_answer = runtime.api.async_answer_doorbell_call.side_effect

    async def answer():
        assert media_owner_stopping(runtime.resources, "doorbell")
        await original_answer()

    async def record(*args, **kwargs):
        assert media_owner_stopping(runtime.resources, "doorbell")
        return {"capture_id": "test"}

    async def prepare():
        assert media_owner_stopping(runtime.resources, "doorbell")

    runtime.api.async_answer_doorbell_call.side_effect = answer
    recording.side_effect = record
    runtime.resources.prepare_doorbell_video_stop.side_effect = prepare
    assert asyncio.run(use_case.capture()) == {"capture_id": "test"}
    assert runtime.resources.media_stop_counts == {}


def test_existing_media_stop_rejects_capture_without_touching_call(capture):
    use_case, entry, _, recording, _ = capture
    runtime = entry.runtime_data
    with media_stop_scope(runtime.resources, "doorbell"):
        with pytest.raises(ServiceValidationError) as err:
            asyncio.run(use_case.capture())
        assert err.value.translation_key == "ring_capture_busy"
        assert runtime.resources.media_stop_counts == {"doorbell": 1}
    runtime.api.async_answer_doorbell_call.assert_not_awaited()
    runtime.api.async_hangup_doorbell_call.assert_not_awaited()
    runtime.resources.prepare_doorbell_video_stop.assert_not_awaited()
    recording.assert_not_awaited()


def test_answer_during_gain_sync_is_not_claimed_for_cleanup(capture, monkeypatch):
    use_case, entry, _, _, status = capture

    async def gain(*args, **kwargs):
        status["bridge"].update(ring_answered=True, ring_audio_active=True)

    monkeypatch.setattr(ring_capture, "async_ensure_doorstation_audio_level", gain)
    assert asyncio.run(use_case.capture()) == {"capture_id": "test"}
    entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
    entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()
    entry.runtime_data.resources.prepare_doorbell_video_stop.assert_not_awaited()
    assert entry.runtime_data.resources.media_stop_counts == {}


def test_video_only_ring_capture_does_not_reserve_answer_admission(capture):
    use_case, entry, _, recording, _ = capture

    async def record(*args, **kwargs):
        assert not media_owner_stopping(entry.runtime_data.resources, "doorbell")
        return {"capture_id": "test"}

    recording.side_effect = record
    assert asyncio.run(use_case.capture(include_audio=False)) == {"capture_id": "test"}
    entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()


@pytest.mark.parametrize("stage", ["initial", "after_gain"])
def test_capture_answer_preserves_capability_check(capture, monkeypatch, stage):
    use_case, entry, _, recording, _ = capture

    def disable():
        entry.runtime_data.capabilities["doorbell_call"] = {"supported": False}

    if stage == "initial":
        disable()
    else:
        async def gain(*args, **kwargs):
            disable()
        monkeypatch.setattr(ring_capture, "async_ensure_doorstation_audio_level", gain)
    with pytest.raises(HomeAssistantError):
        asyncio.run(use_case.capture())
    entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
    recording.assert_not_awaited()


@pytest.mark.parametrize("event", ["call_ended", "doorbell_media_closed", "doorbell_pressed"])
def test_call_event_during_cleanup_does_not_cancel_a_finished_capture(capture, event):
    """The clip exists; the call ending while the cleanup reads the status is no cancel."""

    use_case, entry, bus, _, status = capture
    api = entry.runtime_data.api
    original_status = api.async_doorbell_video_status
    recorded = False

    async def record(*args, **kwargs):
        nonlocal recorded
        recorded = True
        return {"capture_id": "test"}

    async def read_status(*args, **kwargs):
        if recorded:
            bus.fire(entry.entry_id, event)
            await asyncio.sleep(0)
        return await original_status(*args, **kwargs)

    capture[3].side_effect = record
    api.async_doorbell_video_status = read_status

    assert asyncio.run(use_case.capture()) == {"capture_id": "test"}
    # The call changed: no automatic hangup of what may be a new call.
    api.async_hangup_doorbell_call.assert_not_awaited()
    assert bus.listeners == []


def test_journal_attachment_cannot_cancel_a_finished_capture(capture, monkeypatch):
    use_case, entry, bus, recording, _ = capture

    async def attach(key, result):
        assert key == "visit"
        assert result == recording.return_value
        bus.fire(entry.entry_id, "doorbell_pressed")
        await asyncio.sleep(0)

    journal = SimpleNamespace(active="visit", attach_clip=AsyncMock(side_effect=attach))
    monkeypatch.setattr(ring_capture, "get_journal", lambda *args: journal)

    async def run():
        result = await use_case.capture()
        assert result == recording.return_value
        journal.attach_clip.assert_awaited_once()
        entry.runtime_data.api.async_hangup_doorbell_call.assert_not_awaited()

    asyncio.run(run())


def test_journal_does_not_claim_user_supplied_output_paths(capture, monkeypatch):
    use_case, _, _, recording, _ = capture
    journal = SimpleNamespace(active="visit", attach_clip=AsyncMock())
    monkeypatch.setattr(ring_capture, "get_journal", lambda *args: journal)
    assert asyncio.run(use_case.capture(output_path="/media/c300x/user.mp4", include_audio=False)) == recording.return_value
    journal.attach_clip.assert_not_awaited()


@pytest.mark.parametrize("failure", ["status_read", "ring_ended", "answer_timeout", "hangup"])
def test_agent_failures_are_not_reported_as_invalid_input(capture, monkeypatch, failure):
    """An unreachable agent or a call the device dropped is a device failure:
    HomeAssistantError, never ServiceValidationError (invalid service input)."""

    use_case, entry, _, recording, status = capture
    api = entry.runtime_data.api
    if failure == "status_read":
        api.async_doorbell_video_status.side_effect = RuntimeError("agent offline")
    elif failure == "hangup":
        api.async_hangup_doorbell_call.side_effect = RuntimeError("agent offline")
    else:
        monkeypatch.setattr(ring_capture, "_RING_CAPTURE_ANSWER_READY_TIMEOUT_SECONDS", 0.05)
        answered = False

        async def answer():
            nonlocal answered
            answered = True  # the media never becomes ready

        reads_after_answer = 0

        async def read():
            nonlocal reads_after_answer
            if answered:
                reads_after_answer += 1
                if failure == "ring_ended" and reads_after_answer > 1:
                    status["bridge"]["ring_call_active"] = False
            return status

        api.async_answer_doorbell_call.side_effect = answer
        api.async_doorbell_video_status.side_effect = read

    with pytest.raises(HomeAssistantError) as err:
        asyncio.run(use_case.capture())

    assert not isinstance(err.value, ServiceValidationError)
    assert err.value.translation_key == "agent_command_failed"
    if failure == "hangup":
        recording.assert_awaited_once()
        api.async_hangup_doorbell_call.assert_awaited_once()


@pytest.mark.parametrize("hangup_fails", [False, True])
def test_the_ring_is_hung_up_before_the_clip_unit_is_proven(capture, hangup_fails):
    """The unit proof may wait up to 3 s for the agent: the station's call ends first, once."""

    use_case, entry, _, recording, _ = capture
    api = entry.runtime_data.api
    if hangup_fails:
        api.async_hangup_doorbell_call.side_effect = RuntimeError("agent gone")
    proving, proven = asyncio.Event(), asyncio.Event()

    async def record(*_args, after_recording=None, **_kwargs):
        if after_recording is not None:
            await after_recording()
        # The unit proof: a slow agent read.
        proving.set()
        await proven.wait()
        return {"capture_id": "test"}

    recording.side_effect = record

    async def run():
        task = asyncio.create_task(use_case.capture())
        await asyncio.wait_for(proving.wait(), 5)
        try:
            api.async_hangup_doorbell_call.assert_awaited_once()
        finally:
            proven.set()
        proven.set()
        if hangup_fails:
            with pytest.raises(HomeAssistantError):
                await task
        else:
            assert await task == {"capture_id": "test"}
        api.async_hangup_doorbell_call.assert_awaited_once()

    asyncio.run(run())


def test_the_transcript_is_waited_for_outside_the_capture_lock(capture, monkeypatch):
    """A slow speech-to-text entity never keeps the next capture out."""

    use_case, entry, _bus, recording, _status = capture
    seen = []

    async def with_transcript(hass, transcribed_entry, metadata):
        seen.append((hass is use_case._hass, transcribed_entry is entry, dict(metadata),
                     ring_capture._capture_lock(entry.entry_id).locked(),
                     entry.runtime_data.resources.ring_capture_task))
        return {**metadata, "transcript": "Paket für Sie.", "transcribed_at": 1.0}

    monkeypatch.setattr(ring_capture, "async_with_transcript", with_transcript)

    result = asyncio.run(use_case.capture())

    assert result == {"capture_id": "test", "transcript": "Paket für Sie.", "transcribed_at": 1.0}
    assert seen == [(True, True, {"capture_id": "test"}, False, None)]
    # A failed recording has nothing to transcribe.
    recording.side_effect = ValueError("recording failed")
    with pytest.raises(ValueError, match="recording failed"):
        asyncio.run(use_case.capture())
    assert len(seen) == 1
