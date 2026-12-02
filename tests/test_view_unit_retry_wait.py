"""A start refused because the outdoor unit did not answer a moment ago names its reason."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.camera import WebRTCError
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import camera as camera_module
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiConnectionError,
    C300XViewUnitRetryWaitError,
)
from custom_components.bticino_c300x.use_cases.common import raise_agent_command_failed
from tests.test_api import _FakeSession
from tests.test_camera import _stub_rtsp_ready, _webrtc_message_value
from tests.test_camera_view_changes import IDLE, _station_camera

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "bticino_c300x"
REFUSAL = ('{"ok":false,"error":"video_activate_failed",'
           '"last_error":"view_unit_retry_wait","external_media_active":false}')
OFFER = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
# What the agent's status says after it refused.
WAITING = {**IDLE, "bridge": {**IDLE["bridge"], "last_block_reason": "view_unit_retry_wait"},
           "last_block_reason": "view_unit_retry_wait"}


def _activate(status: int, text: str) -> None:
    api = C300XAgentApi(
        _FakeSession(text, response_status=status),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )
    asyncio.run(api.async_activate_doorbell_video(audio=False))


def test_the_agents_refusal_is_its_own_error() -> None:
    with pytest.raises(C300XViewUnitRetryWaitError) as refused:
        _activate(503, REFUSAL)
    assert refused.value.http_status == 503
    assert refused.value.agent_state == "view_unit_retry_wait"


@pytest.mark.parametrize(("status", "text"), [
    # Only this status with this error and reason: anything else is the plain failure.
    (503, '{"ok":false,"error":"video_activate_failed","last_error":"station_busy"}'),
    (503, '{"ok":false,"error":"video_activate_failed","last_error":"view_unit_no_answer:21"}'),
    (503, '{"ok":false,"error":"video_unavailable","last_error":"view_unit_retry_wait"}'),
    (500, REFUSAL),
    (503, "view_unit_retry_wait"),
])
def test_another_failed_activation_stays_the_plain_failure(status: int, text: str) -> None:
    with pytest.raises(C300XAgentApiConnectionError) as failure:
        _activate(status, text)
    assert type(failure.value) is C300XAgentApiConnectionError


def test_the_activation_action_says_why_and_not_that_the_command_failed() -> None:
    async def refused() -> None:
        raise C300XViewUnitRetryWaitError("device agent returned HTTP 503: video_activate_failed")

    with pytest.raises(HomeAssistantError) as error:
        asyncio.run(raise_agent_command_failed(refused(), entry=None))
    assert error.value.translation_key == "view_unit_retry_wait"
    assert error.value.translation_domain == "bticino_c300x"


class _Provider:
    """A WebRTC provider: it asks the camera for its stream once per offer."""

    domain = "go2rtc"

    def __init__(self, catches: bool) -> None:
        self.catches = catches
        self.closed: list[str] = []

    async def async_handle_async_webrtc_offer(
        self, camera: Any, offer_sdp: str, session_id: str, send_message: Any,
    ) -> None:
        try:
            await camera.stream_source()
        except HomeAssistantError as err:
            if not self.catches:
                raise
            # Home Assistant's go2rtc provider: its own error for a failed stream source.
            send_message(WebRTCError("go2rtc_webrtc_offer_failed", str(err)))
            return
        send_message({"type": "answer", "sdp": "v=0\r\n"})

    def async_close_session(self, session_id: str) -> None:
        self.closed.append(session_id)


async def _offer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception | None, catches: bool,
                 ) -> tuple[list[Any], list[bool], Any, _Provider]:
    hass, camera, api, _push, removers = await _station_camera(tmp_path)
    try:
        activations: list[bool] = []

        async def activate(audio: bool = True) -> dict[str, Any]:
            activations.append(audio)
            if failure is not None:
                # The agent's status names the refusal from then on.
                api.status = WAITING
                raise failure
            return {"ok": True, "audio": audio}

        api.async_activate_doorbell_video = activate
        provider = _Provider(catches)

        async def supported(_hass: Any, _source: str) -> Any:
            return provider

        monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", supported)
        _stub_rtsp_ready(camera)
        sent: list[Any] = []
        await camera.async_handle_async_webrtc_offer(OFFER, "session-1", sent.append)
        await hass.async_block_till_done()
        return sent, activations, camera, provider
    finally:
        for remove in removers:
            remove()
        await hass.async_stop(force=True)


@pytest.mark.parametrize("catches", [True, False])
def test_a_refused_stream_start_reaches_the_card_as_its_reason_and_is_not_repeated(
    tmp_path, monkeypatch, catches: bool,
) -> None:
    refusal = C300XViewUnitRetryWaitError("device agent returned HTTP 503: video_activate_failed")
    sent, activations, camera, provider = asyncio.run(_offer(tmp_path, monkeypatch, refusal, catches))

    assert [(_webrtc_message_value(m, "type"), _webrtc_message_value(m, "code")) for m in sent] == [
        ("error", "view_unit_retry_wait")]
    # Neither an HTTP status nor the agent's wording reaches the card.
    assert not re.search(r"HTTP|503|video_activate_failed", _webrtc_message_value(sent[0], "message"))
    # One request: Home Assistant does not ask the agent again on its own.
    assert len(activations) == 1
    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-1"]
    # The camera's state names the reason too.
    assert camera.extra_state_attributes["last_video_block_reason"] == "view_unit_retry_wait"


def test_another_start_failure_keeps_its_webrtc_error(tmp_path, monkeypatch) -> None:
    failure = C300XAgentApiConnectionError("device agent returned HTTP 503: video_activate_failed")
    sent, activations, _camera, _provider = asyncio.run(_offer(tmp_path, monkeypatch, failure, False))

    assert [_webrtc_message_value(m, "code") for m in sent] == ["bticino_webrtc_offer_failed"]
    assert len(activations) == 1


def test_a_provider_error_of_a_started_stream_keeps_its_code(tmp_path, monkeypatch) -> None:
    class _LateError(_Provider):
        async def async_handle_async_webrtc_offer(
            self, camera: Any, offer_sdp: str, session_id: str, send_message: Any,
        ) -> None:
            await camera.stream_source()
            send_message(WebRTCError("go2rtc_webrtc_offer_failed", "EOF"))

    async def run() -> list[Any]:
        hass, camera, _api, _push, removers = await _station_camera(tmp_path)
        try:
            provider = _LateError(True)

            async def supported(_hass: Any, _source: str) -> Any:
                return provider

            monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", supported)
            _stub_rtsp_ready(camera)
            sent: list[Any] = []
            await camera.async_handle_async_webrtc_offer(OFFER, "session-1", sent.append)
            await hass.async_block_till_done()
            return sent
        finally:
            for remove in removers:
                remove()
            await hass.async_stop(force=True)

    sent = asyncio.run(run())
    assert [(_webrtc_message_value(m, "code"), _webrtc_message_value(m, "message")) for m in sent] == [
        ("go2rtc_webrtc_offer_failed", "EOF")]


def test_the_refusal_text_is_plain_in_every_language() -> None:
    assert json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))[
        "exceptions"]["view_unit_retry_wait"]["message"] == (
        "The outdoor unit did not answer the station's request for its picture. "
        "The station is not asked again for about a minute; try again then.")
    messages = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))["exceptions"]["view_unit_retry_wait"]["message"]
        for path in (INTEGRATION / "translations").glob("*.json")
    }
    assert set(messages) == {"de", "en", "es", "fr", "it"}
    assert len(set(messages.values())) == 5
    for language, message in messages.items():
        # No agent, error code or HTTP wording reaches the user.
        assert not re.search(r"agent|503|retry_wait|HTTP|\{", message, re.IGNORECASE), language


def test_the_card_has_a_text_in_every_language_for_each_refusal_it_is_sent() -> None:
    from custom_components.bticino_c300x.camera_media.start_refusal import CARD_REFUSALS

    frontend = INTEGRATION / "frontend"
    texts = (frontend / "c300x-translations.js").read_text(encoding="utf-8")
    card = (frontend / "c300x-doorbell-call-card.js").read_text(encoding="utf-8")
    assert set(CARD_REFUSALS) == {"view_unit_retry_wait"}
    for refusal in CARD_REFUSALS:
        assert len(re.findall(rf"^    {refusal}: \"[^\"]+\",$", texts, re.MULTILINE)) == 5, refusal
        assert f'err?.code === "{refusal}"' in card, refusal


def test_the_documentation_names_the_refusal_with_its_text() -> None:
    message = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))[
        "exceptions"]["view_unit_retry_wait"]["message"]
    reference = " ".join((ROOT / "docs/reference.md").read_text(encoding="utf-8").split())
    assert f'"{message.split(".")[0]}"' in reference
