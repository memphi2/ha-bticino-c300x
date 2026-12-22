"""Home Assistant actions for stations and entrances."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ._api_calls import valid_press_seq
from .call_unlock import require_call_id, unlock_call
from .camera_picture import PICTURE_SCHEMA, camera_picture
from .const import (
    DATA_RUNTIME_ENTRIES,
    DOMAIN,
    SERVICE_ACTIVATE_DOORBELL_VIDEO,
    SERVICE_ANSWER_CALL,
    SERVICE_CAPTURE_DOORBELL_CALL,
    SERVICE_EVALUATE_RING_ANALYSIS,
    SERVICE_HANGUP_CALL,
    SERVICE_PLAY_MESSAGE,
    SERVICE_REPLY_TO_CALL,
    SERVICE_START_HOME_CALL,
    SERVICE_STOP_HOME_CALL,
    SERVICE_WRITE_TEXT_MEMO,
)
from .display_alerts import async_show_notification
from .display_notifications import (
    DISMISS_SCHEMA,
    SHOW_SCHEMA,
    display_notification_service_error,
    notifications_for_entry,
)
from .exceptions import service_validation_error
from .notify import SEND_ALERT_SCHEMA, async_send_alert, panel_for_entry
from .picture_memory import get_picture_memory
from .schema_compat import vol
from .service_authorization import authorized_service
from .service_schema import (
    ATTR_ANNOUNCEMENT_PATH as _ATTR_ANNOUNCEMENT_PATH,
)
from .service_schema import (
    ATTR_AUDIO as _ATTR_AUDIO,
)
from .service_schema import (
    ATTR_CALL_ID as _ATTR_CALL_ID,
)
from .service_schema import (
    ATTR_CAPTURE_MODE as _ATTR_CAPTURE_MODE,
)
from .service_schema import (
    ATTR_CAPTURE_PATH as _ATTR_CAPTURE_PATH,
)
from .service_schema import (
    ATTR_DECISION_PATH as _ATTR_DECISION_PATH,
)
from .service_schema import (
    ATTR_DURATION_SECONDS as _ATTR_DURATION_SECONDS,
)
from .service_schema import (
    ATTR_EXPECTED_PHRASE as _ATTR_EXPECTED_PHRASE,
)
from .service_schema import (
    ATTR_INCLUDE_AUDIO as _ATTR_INCLUDE_AUDIO,
)
from .service_schema import (
    ATTR_LANGUAGE as _ATTR_LANGUAGE,
)
from .service_schema import (
    ATTR_MEDIA_PLAYER_ENTITY_ID as _ATTR_MEDIA_PLAYER_ENTITY_ID,
)
from .service_schema import (
    ATTR_MESSAGE as _ATTR_MESSAGE,
)
from .service_schema import (
    ATTR_OUTPUT_PATH as _ATTR_OUTPUT_PATH,
)
from .service_schema import (
    ATTR_READ as _ATTR_READ,
)
from .service_schema import (
    ATTR_TEXT as _ATTR_TEXT,
)
from .service_schema import (
    ATTR_TTS_ENGINE as _ATTR_TTS_ENGINE,
)
from .service_schema import (
    ATTR_UNLOCK_ON_MATCH as _ATTR_UNLOCK_ON_MATCH,
)
from .service_schema import (
    ATTR_WAV_OUTPUT_DIR as _ATTR_WAV_OUTPUT_DIR,
)
from .service_schema import (
    boolean_service_value as _boolean_service_value,
)
from .service_schema import (
    capture_duration_seconds as _capture_duration_seconds,
)
from .service_schema import (
    home_call_duration_seconds as _home_call_duration_seconds,
)
from .service_schema import (
    reply_message as _reply_message,
)
from .service_schema import (
    text_memo_text as _text_memo_text,
)
from .service_target import TARGET_FIELDS, ServiceTarget, resolve_service_target
from .use_cases.call_reply import CallReplyUseCase
from .use_cases.doorbell_video import DoorbellVideoUseCase
from .use_cases.home_call import HomeCallUseCase
from .use_cases.memos import MemosUseCase
from .use_cases.messages import MessagesUseCase
from .use_cases.reception import VisitorReception
from .use_cases.ring_analysis import RingAnalysisUseCase
from .use_cases.ring_call import RingCallUseCase
from .use_cases.ring_capture import RingCaptureUseCase

_BASE_SERVICES_MARKER = "__services_registered"
_RESPONSE_SERVICES = {
    SERVICE_CAPTURE_DOORBELL_CALL, SERVICE_REPLY_TO_CALL, "camera_picture", "receive_visitor",
}
type _ServiceHandler = Callable[[ServiceCall], Awaitable[dict[str, Any] | None]]
type _ServiceSpec = tuple[str, _ServiceHandler, vol.Schema]


class _EntryRuntimeProxy:
    """Expose stored runtime data for HA ConfigEntry objects without attributes."""

    def __init__(self, entry: Any, runtime_data: Any) -> None:
        self._entry = entry
        self.runtime_data = runtime_data

    def __getattr__(self, name: str) -> Any:
        return getattr(self._entry, name)


def _target_for_call(hass: HomeAssistant, call: ServiceCall) -> ServiceTarget:
    target = resolve_service_target(hass, call)
    return ServiceTarget(_entry_with_runtime_data(hass, target.entry), target.unit_id)


def _entry_for_call(hass: HomeAssistant, call: ServiceCall) -> Any:
    return _target_for_call(hass, call).entry


def _entry_with_runtime_data(hass: HomeAssistant, entry: Any) -> Any:
    """Return an entry object with runtime_data or fail as a service error."""

    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is not None:
        return entry

    runtime_entries = hass.data.get(DOMAIN, {}).get(DATA_RUNTIME_ENTRIES, {})
    runtime_data = runtime_entries.get(getattr(entry, "entry_id", None))
    if runtime_data is None:
        raise service_validation_error("agent_command_failed", entry=entry)
    return _EntryRuntimeProxy(entry, runtime_data)


def _press_seq(value: Any) -> int:
    press = valid_press_seq(value)
    if press is None or press >= 2**31:
        raise vol.Invalid("invalid press sequence")
    return press


def _targeted(fields: dict[Any, Any] | None = None) -> vol.Schema:
    return vol.Schema({**TARGET_FIELDS, **(fields or {})})


class _C300XServiceHandlers:
    """Bound service handlers for one Home Assistant instance."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._receptions: dict[str, VisitorReception] = {}

    async def async_camera_picture(self, call: ServiceCall) -> dict[str, Any]:
        target = _target_for_call(self._hass, call)
        api = target.entry.runtime_data.api
        memory = get_picture_memory(self._hass, target.entry.entry_id)
        if memory is None:
            raise service_validation_error("picture_target_mismatch")
        async with memory.transaction(target.unit_id, call.data) as scope:
            if call.data.get("reset"):
                return await memory.async_reset(api, target.unit_id)
            values = await camera_picture(api, call.data)
            if memory.scope != scope:
                return {}
            memory.note(call.data.get("control"), call.data.get("value"), values)
            return values

    async def async_send_alert(self, call: ServiceCall) -> None:
        await async_send_alert(self._hass, call)

    async def async_panel_message(self, call: ServiceCall) -> None:
        """Show a short line in the station's Smart Home panel."""
        panel = panel_for_entry(_entry_for_call(self._hass, call))
        await panel.notify(call.data["message"], call.data["wake"])

    async def async_stop_doorbell_video(self, call: ServiceCall) -> None:
        await DoorbellVideoUseCase(_entry_for_call(self._hass, call)).stop()

    async def async_unlock_call(self, call: ServiceCall) -> None:
        await unlock_call(self._hass, call.data["entity_id"], call.data["call_id"])

    async def async_show_display_notification(self, call: ServiceCall) -> None:
        entry = _entry_for_call(self._hass, call)
        try:
            await async_show_notification(self._hass, entry, _without_target(call.data))
        except ValueError as err:
            raise display_notification_service_error(err, entry) from err

    async def async_dismiss_display_notification(self, call: ServiceCall) -> None:
        entry = _entry_for_call(self._hass, call)
        try:
            notifications_for_entry(self._hass, entry).dismiss(call.data["notification_id"])
        except ValueError as err:
            raise display_notification_service_error(err, entry) from err

    async def async_activate_doorbell_video(self, call: ServiceCall) -> None:
        """Activate or renew the doorbell video; a unit target names the unit."""

        target = _target_for_call(self._hass, call)
        await DoorbellVideoUseCase(target.entry).activate(
            audio=bool(call.data.get(_ATTR_AUDIO, True)), unit=target.unit_id,
        )

    async def async_answer_call(self, call: ServiceCall) -> None:
        """Answer a call through the agent: ``call_id``, else the current call.

        A unit target answers only a current call of that unit.
        """

        target = _target_for_call(self._hass, call)
        call_id = call.data.get(_ATTR_CALL_ID)
        receiver = self._receptions.get(target.entry.entry_id)
        if receiver and await receiver.take_over(target.entry, call_id, target.unit_id):
            return
        await RingCallUseCase(target.entry).answer(call_id, target.unit_id)

    async def async_receive_visitor(self, call: ServiceCall) -> dict[str, Any]:
        """One question and one fixed response, never a voice command."""
        target = _target_for_call(self._hass, call)
        key = target.entry.entry_id
        if key in self._receptions:
            raise service_validation_error("call_reply_busy", entry=target.entry)
        receiver = VisitorReception(self._hass, target.entry, target.unit_id, call.data)
        self._receptions[key] = receiver
        try:
            return await receiver.receive()
        finally:
            del self._receptions[key]

    async def async_hangup_call(self, call: ServiceCall) -> None:
        """Hang up a call through the agent: ``call_id``, else the current call.

        A unit target hangs up only a current call of that unit.
        """

        target = _target_for_call(self._hass, call)
        await RingCallUseCase(target.entry).hangup(call.data.get(_ATTR_CALL_ID), target.unit_id)

    async def async_reply_to_call(self, call: ServiceCall) -> dict[str, Any]:
        """Answer a ringing call, say one sentence at its outdoor unit and hang up.

        A unit target replies only to a current call of that unit.
        """

        target = _target_for_call(self._hass, call)
        return await CallReplyUseCase(self._hass, target.entry).reply(
            call.data[_ATTR_MESSAGE],
            press_seq=call.data.get("press_seq"),
            call_id=call.data.get(_ATTR_CALL_ID),
            unit_id=target.unit_id,
            engine=call.data.get(_ATTR_TTS_ENGINE),
            language=call.data.get(_ATTR_LANGUAGE),
        )

    async def async_capture_doorbell_call(self, call: ServiceCall) -> dict[str, Any]:
        """Capture a short C300X doorbell ring-call clip on Home Assistant."""

        target = _target_for_call(self._hass, call)
        return await RingCaptureUseCase(self._hass, target.entry).capture(
            capture_mode=call.data.get(_ATTR_CAPTURE_MODE, "ring"),
            unit_id=target.unit_id,
            call_id=call.data.get(_ATTR_CALL_ID),
            press_seq=call.data.get("press_seq"),
            output_path=call.data.get(_ATTR_OUTPUT_PATH),
            wav_output_dir=call.data.get(_ATTR_WAV_OUTPUT_DIR),
            duration_seconds=call.data.get(_ATTR_DURATION_SECONDS, 5),
            include_audio=bool(call.data.get(_ATTR_INCLUDE_AUDIO, True)),
            announcement_path=call.data.get(_ATTR_ANNOUNCEMENT_PATH),
        )

    async def async_evaluate_ring_analysis(self, call: ServiceCall) -> None:
        """Compare a recording's transcript with a phrase and optionally open the calling unit."""

        unlock_on_match = bool(call.data.get(_ATTR_UNLOCK_ON_MATCH, False))

        def unlock_target() -> tuple[Any, str | None]:
            target = _target_for_call(self._hass, call)
            return target.entry, target.unit_id

        await RingAnalysisUseCase(self._hass).evaluate(
            expected_phrase=call.data[_ATTR_EXPECTED_PHRASE],
            capture_path=call.data.get(_ATTR_CAPTURE_PATH),
            decision_path=call.data.get(_ATTR_DECISION_PATH),
            unlock_on_match=unlock_on_match,
            unlock_target_provider=unlock_target,
        )

    async def async_start_home_call(self, call: ServiceCall) -> None:
        """Start a local Home Call to the C300X."""

        entry = _entry_for_call(self._hass, call)
        await HomeCallUseCase(entry).start(
            duration_seconds=call.data.get(_ATTR_DURATION_SECONDS)
        )

    async def async_stop_home_call(self, call: ServiceCall) -> None:
        """Stop the local Home Call to the C300X."""

        entry = _entry_for_call(self._hass, call)
        await HomeCallUseCase(entry).stop()

    async def async_play_message(self, call: ServiceCall) -> None:
        """Play the latest item of the requested type on the selected player."""
        entry = _entry_for_call(self._hass, call)
        player = call.data[_ATTR_MEDIA_PLAYER_ENTITY_ID]
        if call.data["message_type"] == "video_message":
            await MessagesUseCase(self._hass, entry).play_latest_video_message(player)
        else:
            await MemosUseCase(self._hass, entry).play_latest_voice_memo(player)

    async def async_write_text_memo(self, call: ServiceCall) -> None:
        """Create a local text memo on the C300X."""

        entry = _entry_for_call(self._hass, call)
        await MemosUseCase(self._hass, entry).write_text_memo(
            call.data[_ATTR_TEXT],
            read=bool(call.data.get(_ATTR_READ, False)),
        )


def _without_target(data: Any) -> dict[str, Any]:
    return {key: value for key, value in dict(data).items() if key not in {"device_id", "entity_id"}}


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register domain services."""

    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_BASE_SERVICES_MARKER):
        return
    _register_base_services(hass, _C300XServiceHandlers(hass))
    domain_data[_BASE_SERVICES_MARKER] = True


def _register_base_services(hass: HomeAssistant, handlers: _C300XServiceHandlers) -> None:
    from homeassistant.core import SupportsResponse

    for service_name, handler, schema in _base_service_specs(handlers):
        hass.services.async_register(
            DOMAIN, service_name,
            authorized_service(hass, service_name, handler, lambda call: _entry_for_call(hass, call)),
            schema=schema,
            supports_response=(
                SupportsResponse.OPTIONAL if service_name in _RESPONSE_SERVICES else SupportsResponse.NONE
            ),
        )


def _base_service_specs(handlers: _C300XServiceHandlers) -> tuple[_ServiceSpec, ...]:
    """Every service of the integration."""

    return (
        ("send_alert", handlers.async_send_alert, SEND_ALERT_SCHEMA),
        ("show_display_notification", handlers.async_show_display_notification, SHOW_SCHEMA.extend(TARGET_FIELDS)),
        ("dismiss_display_notification", handlers.async_dismiss_display_notification,
         DISMISS_SCHEMA.extend(TARGET_FIELDS)),
        ("panel_message", handlers.async_panel_message, _targeted({
            vol.Required("message"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=48)),
            vol.Optional("wake", default=False): _boolean_service_value,
        })),
        (SERVICE_ACTIVATE_DOORBELL_VIDEO, handlers.async_activate_doorbell_video,
         _targeted({vol.Optional(_ATTR_AUDIO, default=True): _boolean_service_value})),
        (SERVICE_ANSWER_CALL, handlers.async_answer_call, _targeted({vol.Optional(_ATTR_CALL_ID): require_call_id})),
        ("unlock_call", handlers.async_unlock_call, vol.Schema({
            vol.Required("entity_id"): vol.All(str, cv.entity_domain("button")),
            vol.Required(_ATTR_CALL_ID): require_call_id,
        })),
        (SERVICE_HANGUP_CALL, handlers.async_hangup_call, _targeted({vol.Optional(_ATTR_CALL_ID): require_call_id})),
        (SERVICE_REPLY_TO_CALL, handlers.async_reply_to_call, _targeted({
            vol.Optional(_ATTR_CALL_ID): require_call_id,
            vol.Optional("press_seq"): _press_seq,
            vol.Required(_ATTR_MESSAGE): _reply_message,
            vol.Optional(_ATTR_TTS_ENGINE): cv.string,
            vol.Optional(_ATTR_LANGUAGE): cv.string,
        })),
        ("receive_visitor", handlers.async_receive_visitor, _targeted({
            vol.Required(_ATTR_CALL_ID): require_call_id,
            vol.Required("press_seq"): _press_seq,
            vol.Required("pipeline_id"): _reply_message,
            vol.Required("greeting"): _reply_message,
            vol.Required("phrase"): _reply_message,
            vol.Required("reply"): _reply_message,
            vol.Required("fallback"): _reply_message,
            vol.Optional("listen_seconds", default=8): vol.All(int, vol.Range(min=2, max=15)),
        })),
        (SERVICE_CAPTURE_DOORBELL_CALL, handlers.async_capture_doorbell_call, _targeted({
            vol.Optional(_ATTR_CALL_ID): require_call_id,
            vol.Optional("press_seq"): _press_seq,
            vol.Optional(_ATTR_OUTPUT_PATH): cv.string,
            vol.Optional(_ATTR_CAPTURE_MODE, default="ring"): vol.In(("ring", "on_demand")),
            vol.Optional(_ATTR_DURATION_SECONDS, default=5): _capture_duration_seconds,
            vol.Optional(_ATTR_INCLUDE_AUDIO, default=True): _boolean_service_value,
            vol.Optional(_ATTR_WAV_OUTPUT_DIR): cv.string,
            vol.Optional(_ATTR_ANNOUNCEMENT_PATH): cv.string,
        })),
        (SERVICE_START_HOME_CALL, handlers.async_start_home_call,
         _targeted({vol.Optional(_ATTR_DURATION_SECONDS): _home_call_duration_seconds})),
        (SERVICE_STOP_HOME_CALL, handlers.async_stop_home_call, _targeted()),
        ("camera_picture", handlers.async_camera_picture, PICTURE_SCHEMA.extend(TARGET_FIELDS)),
        ("stop_doorbell_video", handlers.async_stop_doorbell_video, _targeted()),
        (SERVICE_EVALUATE_RING_ANALYSIS, handlers.async_evaluate_ring_analysis, _targeted({
            vol.Required(_ATTR_EXPECTED_PHRASE): cv.string,
            vol.Optional(_ATTR_CAPTURE_PATH): cv.string,
            vol.Optional(_ATTR_DECISION_PATH): cv.string,
            vol.Optional(_ATTR_UNLOCK_ON_MATCH, default=False): _boolean_service_value,
        })),
        (SERVICE_PLAY_MESSAGE, handlers.async_play_message, _targeted({
            vol.Required("message_type"): vol.In(("video_message", "voice_memo")),
            vol.Required(_ATTR_MEDIA_PLAYER_ENTITY_ID): cv.entity_domain("media_player"),
        })),
        (SERVICE_WRITE_TEXT_MEMO, handlers.async_write_text_memo, _targeted({
            vol.Required(_ATTR_TEXT): _text_memo_text,
            vol.Optional(_ATTR_READ, default=False): _boolean_service_value,
        })),
    )
