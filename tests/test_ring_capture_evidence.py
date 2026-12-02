"""A ring recording keeps its unit only as far as the ring's record proves it.

The agent's events reach the call registry through the integration's webhook
handler on a real Home Assistant bus, from the ring's start on; the recording
decides from that record once the clip is complete. Then the ring analysis
opens the door of a recording that kept its unit, and names why it refuses one
that did not.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from agent_event_path import (
    agent_event,
    agent_only,
    connect,
    fake_agent,
    ring_press,
    view_frame,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from test_ring_capture import (
    _capture_fakes,
    _FakeApi,
    _FakeEntry,
    _FakeHass,
    _FakeRuntimeData,
)

from custom_components.bticino_c300x import ring_capture as ring_capture_module
from custom_components.bticino_c300x.call_evidence import Proof, proven_unit
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media.capture_binding import (
    RingCaptureBinding,
)
from custom_components.bticino_c300x.const import CONF_AGENT_HOST, CONF_VIDEO_PORT
from custom_components.bticino_c300x.data import C300XEventState
from custom_components.bticino_c300x.ring_capture import (
    async_capture_doorbell_ring_call,
)
from custom_components.bticino_c300x.use_cases.ring_analysis import RingAnalysisUseCase

CALL = "00000001-1"
# The agent sends a press pending; the caller frame names unit 20 (ring_press).
FRAMES = {
    "own_unit": view_frame("20", "unit", "20", call_id=CALL, unit="20"),
    "camera": view_frame("21#2", "camera", call_id=CALL, unit="20"),
    "other_unit": view_frame("21", "unit", "21", call_id=CALL, unit="20"),
    "unknown": view_frame("29", "unknown", call_id=CALL, unit="20"),
}


def _ring_station(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, HomeAssistant]:
    hass = _FakeHass(tmp_path / "config")
    api = _FakeApi({"audio_stream_path": "/doorbell"})
    api.async_unlock_recorded_ring = AsyncMock(return_value={"ok": True})  # type: ignore[attr-defined]
    runtime = _FakeRuntimeData(api, event_state=C300XEventState(audio_codec="speex"))
    runtime.calls = C300XCallRegistry()  # type: ignore[attr-defined]
    entry = _FakeEntry(runtime, {CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554})
    agent = HomeAssistant(str(tmp_path / "ha"))
    connect(monkeypatch, agent, entry)
    # The recording runs on the same Home Assistant as the webhook; the
    # agent's call list is the fake agent's, fed by the same events.
    hass.bus = agent.bus  # type: ignore[attr-defined]
    return hass, entry, agent


async def _record(
    hass: Any, entry: Any, agent: HomeAssistant, monkeypatch: pytest.MonkeyPatch, when: str, frame: str | None,
    *, ring: bool = True, press: int = 1,
) -> dict[str, Any]:
    target = Path(hass.config.path("www", "c300x", "clip.mp4"))
    if ring:
        await ring_press(agent, entry, CALL)

    async def ready(_url: str) -> None:
        if when == "rtsp_wait" and frame is not None:
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES[frame])

    async def ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.to_thread(target.write_bytes, b"clip")
        if when == "recording" and frame is not None:
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES[frame])

    _capture_fakes(monkeypatch, ffmpeg)
    monkeypatch.setattr(ring_capture_module, "_async_wait_rtsp_ready", ready)
    return await async_capture_doorbell_ring_call(
        hass, entry, output_path=str(target), binding=RingCaptureBinding(CALL, "20", press),
    )


@pytest.mark.parametrize(("when", "frame", "kept"), [
    ("recording", None, True),
    ("recording", "own_unit", True),
    ("rtsp_wait", "camera", False),
    ("rtsp_wait", "other_unit", False),
    ("recording", "camera", False),
    ("recording", "other_unit", False),
    ("recording", "unknown", False),
])
def test_a_ring_recording_keeps_its_unit_only_while_the_display_shows_it(tmp_path, monkeypatch, when, frame, kept):
    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        metadata = await _record(hass, entry, agent, monkeypatch, when, frame)
        assert metadata["call_id"] == CALL and metadata["press_seq"] == 1
        assert metadata["unit_id"] == ("20" if kept else None)
        assert metadata.get("unit_withheld") == (None if kept else "unit_unproven")
        assert metadata.get("unit_unproven_reason") == (None if kept else "display_switched")
        stored = json.loads(await asyncio.to_thread(Path(metadata["metadata_path"]).read_text))
        assert (stored["unit_id"], stored.get("unit_withheld")) == (metadata["unit_id"], metadata.get("unit_withheld"))

    asyncio.run(run())


@pytest.mark.parametrize("frame", [None, "own_unit", "camera"])
def test_the_ring_analysis_opens_only_the_door_of_a_proven_recording(tmp_path, monkeypatch, frame):
    """A single-unit ring as captured still opens its door; a display switch refuses, with its reason."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", frame)
        result = Path(hass.config.path("c300x", "analysis", "result.json"))
        await asyncio.to_thread(result.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(result.write_text, json.dumps({
            "capture_id": metadata["capture_id"], "capture_path": metadata["metadata_path"],
            "wav_path": metadata["raw_wav_path"], "transcript": "open the door", "phrase_match": True,
        }))
        unlock = entry.runtime_data.api.async_unlock_recorded_ring
        evaluate = RingAnalysisUseCase(hass).evaluate(
            result_path=str(result), decision_path=str(result.with_name("decision.json")),
            expected_phrase="open the door", unlock_on_match=True, unlock_entry=entry,
        )
        if frame == "camera":
            with pytest.raises(ServiceValidationError) as refused:
                await evaluate
            assert refused.value.translation_key == "ring_capture_unit_unproven"
            unlock.assert_not_awaited()
        else:
            await evaluate
            unlock.assert_awaited_once_with("20", CALL, 1)

    asyncio.run(run())


def test_a_recording_without_its_rings_record_names_no_unit(tmp_path, monkeypatch):
    """The ring has no record (its first press was not the first event HA received): no unit."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None)
        assert metadata["unit_id"] == "20"
        entry.runtime_data.calls.evidence.clear()
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert metadata["unit_id"] is None and "unit_withheld" not in metadata

    asyncio.run(run())


async def _refusal(hass: Any, entry: Any, metadata: dict[str, Any]) -> str | None:
    """The ring analysis' translated refusal of a recording that matched its phrase, None when it opened."""

    result = Path(hass.config.path("c300x", "analysis", "result.json"))
    await asyncio.to_thread(result.parent.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(result.write_text, json.dumps({
        "capture_id": metadata["capture_id"], "capture_path": metadata["metadata_path"],
        "wav_path": metadata["raw_wav_path"], "transcript": "open the door", "phrase_match": True,
    }))
    try:
        await RingAnalysisUseCase(hass).evaluate(
            result_path=str(result), decision_path=str(result.with_name("decision.json")),
            expected_phrase="open the door", unlock_on_match=True, unlock_entry=entry,
        )
    except ServiceValidationError as refused:
        return refused.translation_key
    return None


@pytest.mark.parametrize("views_end", [False, True])
def test_display_toggles_during_a_ring_never_rebuild_its_record(tmp_path, monkeypatch, views_end):
    """The display switches 21/20 eight times during a unit-20 ring: the ring keeps its contradiction."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await ring_press(agent, entry, CALL)
        for toggle in range(1, 9):
            view = f"00000001-{toggle + 1}"
            await agent_event(agent, entry, "call.view_started", {"call_id": view, "unit": "21"})
            await agent_event(agent, entry, "doorbell.view_requested",
                              view_frame("21", "unit", "21", call_id=view, unit="21"))
            if views_end:
                await agent_event(agent, entry, "call.ended", {"call_id": view, "reason": "hangup"})
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        assert CALL in registry.calls and len(registry.evidence) <= 8
        assert any(frame.unit == "21" for frame in registry.call_evidence(CALL).frames)
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"
        entry.runtime_data.api.async_unlock_recorded_ring.assert_not_awaited()

    asyncio.run(run())


def test_a_ring_whose_record_was_dropped_is_refused_as_switched(tmp_path, monkeypatch):
    """Eight newer live rings push the ring's record out: a later frame of its unit does not rebuild it."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await ring_press(agent, entry, CALL)
        # Home Assistant's own bookkeeping: the agent keeps one live ring.
        for ring in range(2, 10):
            await ring_press(agent, entry, f"00000001-{ring}", agent_sees=False)
        assert CALL not in registry.evidence
        await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        assert CALL not in registry.evidence
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"
        # Memory stays bounded however many calls pass.
        for ring in range(10, 200):
            await ring_press(agent, entry, f"00000001-{ring}", agent_sees=False)
        assert len(registry.evidence) <= 8 and len(registry.lost) <= 64 and len(registry.calls) <= 8

    asyncio.run(run())


def test_a_ring_the_registry_no_longer_holds_is_refused_as_switched(tmp_path, monkeypatch):
    """The ring ended and fell out of the agent's call list: its record proves nothing for it."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await ring_press(agent, entry, CALL)
        # Home Assistant's own bookkeeping; the agent still lists the ring.
        await agent_event(agent, entry, "call.ended", {"call_id": CALL, "reason": "hangup"}, agent_sees=False)
        registry.set_calls(SimpleNamespace(calls=(), station_state=None))
        assert CALL not in registry.calls and CALL in registry.evidence
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"

    asyncio.run(run())


def test_more_frames_than_a_record_keeps_prove_nothing(tmp_path, monkeypatch):
    """Past MAX_FRAMES the record stops listing frames: the ring is refused as switched, even on its own unit."""

    from custom_components.bticino_c300x.call_evidence import MAX_FRAMES

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        await ring_press(agent, entry, CALL)
        for _ in range(MAX_FRAMES + 1):
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"

    asyncio.run(run())


def test_a_ring_first_named_by_its_second_press_gets_no_record(tmp_path, monkeypatch):
    """The first event of the ring HA received is press 2: no record opens, later frames prove nothing."""

    async def run() -> None:
        _hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await ring_press(agent, entry, CALL, 2)
        await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        assert registry.call(CALL).press_seq == 2 and CALL not in registry.evidence
        assert proven_unit(registry.call(CALL), registry.call_evidence(CALL), press_seq=2, read_at=None,
                           decided_at=time.monotonic()) == Proof(None)

    asyncio.run(run())


def _held_ring(entry: Any, press_seq: int = 1) -> None:
    """The agent's call list (renewal, reconnect, restart) holds the ring before any of its events."""

    from custom_components.bticino_c300x._api_calls import normalize_calls

    entry.runtime_data.calls.set_calls(normalize_calls({"current_call_id": CALL, "calls": [{
        "call_id": CALL, "kind": "ring", "state": "ringing", "unit": "20", "attribution": "pending",
        "press_seq": press_seq,
    }]}))


async def _identified_press(agent: HomeAssistant, entry: Any, press_seq: int, unit: str) -> None:
    await ring_press(agent, entry, CALL, press_seq, unit)


def test_a_ring_the_call_list_held_before_its_first_press_keeps_its_unit(tmp_path, monkeypatch):
    """The call list arrived before the ring's first press: the press still starts its record."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        _held_ring(entry)
        await _identified_press(agent, entry, 1, "20")
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == ("20", None)
        assert await _refusal(hass, entry, metadata) is None

    asyncio.run(run())


@pytest.mark.parametrize("earlier", ["view_frame", "press_2"])
def test_a_ring_an_earlier_event_named_gets_no_record(tmp_path, monkeypatch, earlier):
    """Home Assistant reloaded mid-ring: the call list holds the ring, and its first event is not its start."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        _held_ring(entry, 2 if earlier == "press_2" else 1)
        if earlier == "view_frame":
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
            await _identified_press(agent, entry, 1, "20")
        else:
            await _identified_press(agent, entry, 2, "20")
        assert CALL not in entry.runtime_data.calls.evidence
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False,
                                 press=2 if earlier == "press_2" else 1)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, None)

    asyncio.run(run())


def test_a_ring_whose_caller_changes_names_no_unit(tmp_path, monkeypatch):
    """Press 1 is unit 20, press 2 unit 21: press 1 is no longer current, press 2 is not one unit's."""

    async def run() -> None:
        _hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await _identified_press(agent, entry, 1, "20")
        await _identified_press(agent, entry, 2, "21")
        call = registry.call(CALL)
        assert (call.unit, call.press_seq, call.attribution) == ("21", 2, "caller_frame")

        def proof(press_seq: int) -> Proof:
            return proven_unit(call, registry.call_evidence(CALL), press_seq=press_seq, read_at=None,
                               decided_at=time.monotonic())

        assert (proof(1), proof(2)) == (Proof(None), Proof(None, switched=True))
        assert fake_agent(entry).payload()["calls"][0]["display_other"] is True

    asyncio.run(run())


@pytest.mark.parametrize("frame", ["other_unit", "camera", "unknown"])
def test_a_frame_the_agent_never_delivered_still_withholds_the_unit(tmp_path, monkeypatch, frame):
    """The agent could not post a frame (queue full, post lost): HA's record is clean, the agent's is not."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await ring_press(agent, entry, CALL)
        agent_only(entry, "doorbell.view_requested", FRAMES[frame])
        assert {frame.unit for frame in registry.call_evidence(CALL).frames} == {"20"}
        assert proven_unit(registry.call(CALL), registry.call_evidence(CALL), press_seq=1, read_at=None,
                           decided_at=time.monotonic()) == Proof("20")
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        # Only the agent saw the frame: it says the display switched.
        assert metadata["unit_unproven_reason"] == "display_switched"
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"
        entry.runtime_data.api.async_unlock_recorded_ring.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("agent", ["unreadable", "hangs", "no_field", "clean"])
def test_a_recording_keeps_its_unit_only_as_the_agent_confirms(tmp_path, monkeypatch, agent):
    """Read once the clip is complete: an agent that fails, hangs or does not say keeps no unit."""

    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    async def run() -> None:
        hass, entry, events = _ring_station(tmp_path, monkeypatch)
        known = fake_agent(entry)
        await ring_press(events, entry, CALL)

        async def ffmpeg(*_args: Any, **_kwargs: Any) -> None:
            target = Path(hass.config.path("www", "c300x", "clip.mp4"))
            await asyncio.to_thread(target.write_bytes, b"clip")
            if agent == "unreadable":
                known.error = C300XAgentApiConnectionError("agent gone")
            elif agent == "hangs":
                known.hang = True
            elif agent == "no_field":
                known.display_field = False

        _capture_fakes(monkeypatch, ffmpeg)
        monkeypatch.setattr(ring_capture_module, "_async_wait_rtsp_ready", AsyncMock())
        if agent == "hangs":
            from custom_components.bticino_c300x import agent_display

            monkeypatch.setattr(agent_display, "AGENT_DISPLAY_TIMEOUT", 0.05)
        # Without a binding: the recording reads the agent's calls itself.
        metadata = await async_capture_doorbell_ring_call(
            hass, entry, output_path=hass.config.path("www", "c300x", "clip.mp4"),
        )
        assert metadata["call_id"] == CALL
        if agent == "clean":
            assert (metadata["unit_id"], metadata.get("unit_withheld")) == ("20", None)
            assert await _refusal(hass, entry, metadata) is None
            entry.runtime_data.api.async_unlock_recorded_ring.assert_awaited_once_with("20", CALL, 1)
        else:
            # The agent could not be read or does not say: no display switch is claimed.
            assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
            assert metadata["unit_unproven_reason"] == "agent_unconfirmed"
            assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"

    asyncio.run(run())


def test_a_caller_frame_of_another_unit_in_the_same_press_withholds_the_unit(tmp_path, monkeypatch):
    """20 rings, then 21's caller frame in the same press (its own press fell in the duplicate window)."""

    async def run() -> None:
        hass, entry, events = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await _identified_press(events, entry, 1, "20")
        await agent_event(events, entry, "call.caller_identified", {
            "call_id": CALL, "press_seq": 1, "unit": "21", "where": "21", "attribution": "caller_frame",
        })
        call = registry.call(CALL)
        assert (call.unit, call.press_seq) == ("21", 1)
        assert proven_unit(call, registry.call_evidence(CALL), press_seq=1, read_at=None,
                           decided_at=time.monotonic()) == Proof(None, switched=True)
        _capture_fakes(monkeypatch, AsyncMock(side_effect=lambda *_a, **_k: Path(
            hass.config.path("www", "c300x", "clip.mp4")).write_bytes(b"clip")))
        monkeypatch.setattr(ring_capture_module, "_async_wait_rtsp_ready", AsyncMock())
        metadata = await async_capture_doorbell_ring_call(
            hass, entry, output_path=hass.config.path("www", "c300x", "clip.mp4"),
        )
        assert (metadata["call_id"], metadata["unit_id"]) == (CALL, None)
        assert metadata.get("unit_withheld") == "unit_unproven"
        assert await _refusal(hass, entry, metadata) == "ring_capture_unit_unproven"
        entry.runtime_data.api.async_unlock_recorded_ring.assert_not_awaited()

    asyncio.run(run())


def test_a_view_after_the_ring_ended_is_not_the_rings(tmp_path, monkeypatch):
    """Hung up, then the display shows 21: the ring of 20 keeps its unit, at HA and at the agent."""

    async def run() -> None:
        _hass, entry, events = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await _identified_press(events, entry, 1, "20")
        await agent_event(events, entry, "call.ended", {"call_id": CALL, "reason": "hangup"})
        await agent_event(events, entry, "call.view_started", {"call_id": "00000001-2", "unit": "21"})
        await agent_event(events, entry, "doorbell.view_requested",
                          view_frame("21", "unit", "21", call_id="00000001-2", unit="21"))
        await agent_event(events, entry, "doorbell.view_requested", FRAMES["camera"])
        assert proven_unit(registry.call(CALL), registry.call_evidence(CALL), press_seq=1, read_at=None,
                           decided_at=time.monotonic()) == Proof("20")
        assert next(call for call in fake_agent(entry).payload()["calls"]
                    if call["call_id"] == CALL)["display_other"] is False

    asyncio.run(run())


def test_a_view_whose_start_never_reached_home_assistant_still_withholds_the_unit(tmp_path, monkeypatch):
    """The agent opens a view of 21 at its view frame; HA gets the frame but not call.view_started."""

    async def run() -> None:
        _hass, entry, events = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await _identified_press(events, entry, 1, "20")
        await agent_event(events, entry, "doorbell.view_requested", view_frame("21", "unit", "21"))
        listed = fake_agent(entry).payload()
        assert [(c["kind"], c["unit"], c["state"]) for c in listed["calls"]] == [
            ("view", "21", "viewing"), ("ring", "20", "ringing")]
        assert (listed["current_call_id"], listed["calls"][1]["display_other"]) == (CALL, True)
        assert registry.call("fake-view-2") is None
        assert proven_unit(registry.call(CALL), registry.call_evidence(CALL), press_seq=1, read_at=None,
                           decided_at=time.monotonic()) == Proof(None, switched=True)

    asyncio.run(run())


def test_the_ring_is_hung_up_before_the_agent_is_read_for_its_unit(tmp_path, monkeypatch):
    """after_recording (the owner's hangup) runs once the clip is recorded, before the agent read."""

    from custom_components.bticino_c300x import agent_display

    async def run() -> None:
        hass, entry, events = _ring_station(tmp_path, monkeypatch)
        known = fake_agent(entry)
        await ring_press(events, entry, CALL)
        order: list[str] = []
        read = known.async_calls

        async def calls() -> Any:
            order.append("read")
            return await read()

        entry.runtime_data.api.async_calls = calls
        known.hang = True
        monkeypatch.setattr(agent_display, "AGENT_DISPLAY_TIMEOUT", 0.05)
        _capture_fakes(monkeypatch, AsyncMock(side_effect=lambda *_a, **_k: order.append("recorded")))
        monkeypatch.setattr(ring_capture_module, "_async_wait_rtsp_ready", AsyncMock())

        async def hang_up() -> None:
            order.append("hangup")

        metadata = await async_capture_doorbell_ring_call(
            hass, entry, output_path=hass.config.path("www", "c300x", "clip.mp4"), after_recording=hang_up,
        )
        assert order == ["recorded", "hangup", "read"]
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "unit_unproven")
        assert metadata["unit_unproven_reason"] == "agent_unconfirmed"

    asyncio.run(run())
