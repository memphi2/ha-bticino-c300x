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
from agent_event_path import agent_event, connect, view_frame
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
RING = {"raw": "*8*1#1#4#21*11##", "call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"}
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
    # The recording runs on the same Home Assistant as the webhook.
    hass.bus = agent.bus  # type: ignore[attr-defined]

    async def calls() -> Any:
        current = SimpleNamespace(
            call_id=CALL, unit="20", kind="ring", state="answered", attribution="caller_frame", press_seq=1,
        )
        return SimpleNamespace(current_call_id=CALL, calls=(current,))

    monkeypatch.setattr(api, "async_calls", calls, raising=False)
    return hass, entry, agent


async def _record(
    hass: Any, entry: Any, agent: HomeAssistant, monkeypatch: pytest.MonkeyPatch, when: str, frame: str | None,
    *, ring: bool = True,
) -> dict[str, Any]:
    target = Path(hass.config.path("www", "c300x", "clip.mp4"))
    if ring:
        await agent_event(agent, entry, "doorbell.pressed", RING)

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
        hass, entry, output_path=str(target), binding=RingCaptureBinding(CALL, "20", 1),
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
        assert metadata.get("unit_withheld") == (None if kept else "display_switched")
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
            assert refused.value.translation_key == "ring_capture_display_switched"
            unlock.assert_not_awaited()
        else:
            await evaluate
            unlock.assert_awaited_once_with("20", CALL, 1)

    asyncio.run(run())


def test_a_recording_without_its_rings_record_names_no_unit(tmp_path, monkeypatch):
    """HA did not see the ring start (it restarted meanwhile): nothing proves what the display showed."""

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


def _ring(call_id: str) -> dict[str, Any]:
    return {**RING, "call_id": call_id}


@pytest.mark.parametrize("views_end", [False, True])
def test_display_toggles_during_a_ring_never_rebuild_its_record(tmp_path, monkeypatch, views_end):
    """The display switches 21/20 eight times during a unit-20 ring: the ring keeps its contradiction."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await agent_event(agent, entry, "doorbell.pressed", RING)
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
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "display_switched")
        assert await _refusal(hass, entry, metadata) == "ring_capture_display_switched"
        entry.runtime_data.api.async_unlock_recorded_ring.assert_not_awaited()

    asyncio.run(run())


def test_a_ring_whose_record_was_dropped_is_refused_as_switched(tmp_path, monkeypatch):
    """Eight newer live rings push the ring's record out: a later frame of its unit does not rebuild it."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await agent_event(agent, entry, "doorbell.pressed", RING)
        for ring in range(2, 10):
            await agent_event(agent, entry, "doorbell.pressed", _ring(f"00000001-{ring}"))
        assert CALL not in registry.evidence
        await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        assert CALL not in registry.evidence
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "display_switched")
        assert await _refusal(hass, entry, metadata) == "ring_capture_display_switched"
        # Memory stays bounded however many calls pass.
        for ring in range(10, 200):
            await agent_event(agent, entry, "doorbell.pressed", _ring(f"00000001-{ring}"))
        assert len(registry.evidence) <= 8 and len(registry.lost) <= 64 and len(registry.calls) <= 8

    asyncio.run(run())


def test_a_ring_the_registry_no_longer_holds_is_refused_as_switched(tmp_path, monkeypatch):
    """The ring ended and fell out of the agent's call list: its record proves nothing for it."""

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await agent_event(agent, entry, "doorbell.pressed", RING)
        await agent_event(agent, entry, "call.ended", {"call_id": CALL, "reason": "hangup"})
        registry.set_calls(SimpleNamespace(calls=(), station_state=None))
        assert CALL not in registry.calls and CALL in registry.evidence
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "display_switched")
        assert await _refusal(hass, entry, metadata) == "ring_capture_display_switched"

    asyncio.run(run())


def test_more_frames_than_a_record_keeps_prove_nothing(tmp_path, monkeypatch):
    """Past MAX_FRAMES the record stops listing frames: the ring is refused as switched, even on its own unit."""

    from custom_components.bticino_c300x.call_evidence import MAX_FRAMES

    async def run() -> None:
        hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        await agent_event(agent, entry, "doorbell.pressed", RING)
        for _ in range(MAX_FRAMES + 1):
            await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        metadata = await _record(hass, entry, agent, monkeypatch, "recording", None, ring=False)
        assert (metadata["unit_id"], metadata.get("unit_withheld")) == (None, "display_switched")
        assert await _refusal(hass, entry, metadata) == "ring_capture_display_switched"

    asyncio.run(run())


def test_a_ring_whose_first_press_home_assistant_missed_names_no_unit(tmp_path, monkeypatch):
    """Only the second press reached Home Assistant: the display before it is unknown."""

    async def run() -> None:
        _hass, entry, agent = _ring_station(tmp_path, monkeypatch)
        registry = entry.runtime_data.calls
        await agent_event(agent, entry, "doorbell.pressed", {**RING, "press_seq": 2})
        await agent_event(agent, entry, "doorbell.view_requested", FRAMES["own_unit"])
        assert registry.call(CALL).press_seq == 2 and CALL not in registry.evidence
        assert proven_unit(registry.call(CALL), registry.call_evidence(CALL), press_seq=2, read_at=None,
                           decided_at=time.monotonic()) == Proof(None)

    asyncio.run(run())
