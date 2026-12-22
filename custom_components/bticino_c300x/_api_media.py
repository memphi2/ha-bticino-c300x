"""Doorbell video, ring/home calls and audio-codec endpoints."""

from __future__ import annotations

import asyncio
import base64
import re
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import quote

from ._api_calls import normalize_calls, normalize_outdoor_units
from ._api_core import _RESTART_WRITE_TIMEOUT, _C300XApiCore
from ._api_normalize import (
    _doorbell_video_has_ring_call,
    _ok_response,
    normalize_doorbell_call,
    normalize_doorbell_video,
    normalize_home_call,
)
from .agent_contracts import (
    CallsPayload,
    DoorbellVideoStatus,
    HomeCallStatus,
    OutdoorUnitsPayload,
    RingCallStatus,
)
from .api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
    C300XCallNotCurrentError,
    C300XCallUnitPendingError,
    C300XRingCallNotActiveError,
    C300XStationBusyError,
)

if TYPE_CHECKING:
    from .scoped_media_index import MediaOrigin

MAX_SCOPED_SNAPSHOT_BYTES = 256 * 1024
# Base64 of one piece and its JSON frame stay below the agent's request size.
_ANNOUNCEMENT_PIECE = 4500
# The agent closes a connection without an answer when a request is not
# complete within half a second or no request slot is free: a sound gets this
# many more requests for those that got none, each after a short pause.
_ANNOUNCEMENT_RETRIES = 2
_ANNOUNCEMENT_RETRY_SECONDS = 0.3
# While the ringing unit is not known, "current" is asked again this often.
_UNIT_PENDING_POLL_SECONDS = 0.15
# The agent stands in the default unit at the latest this long after the ring.
_UNIT_PENDING_MAX_MS = 1000


def _got_no_answer(err: C300XAgentApiConnectionError) -> bool:
    """True when the request got no answer at all, false for an answer that refuses."""

    return type(err) is C300XAgentApiConnectionError and err.http_status is None


async def _when_unit_known[T](request: Callable[[], Awaitable[T]]) -> T:
    """Run a request for the current call's unit; while that is not known, again until it is.

    The agent names it by the caller frame, about 300 ms after the ring, or
    stands in the default unit after ``retry_after_ms`` (at most 1 s).
    """

    try:
        return await request()
    except C300XCallUnitPendingError as err:
        deadline = time.monotonic() + min(max(err.retry_after_ms, 0), 1000) / 1000 + 0.3
    while True:
        await asyncio.sleep(_UNIT_PENDING_POLL_SECONDS)
        try:
            return await request()
        except C300XCallUnitPendingError:
            if time.monotonic() >= deadline:
                raise


class _ApiMediaMixin(_C300XApiCore):
    """Doorbell video, ring/home calls and audio-codec endpoints."""

    async def async_video_sources(self) -> dict[str, list[dict[str, Any]]]:
        """Discover named cameras without starting or renewing video."""

        from .video_sources import normalize_video_sources

        return normalize_video_sources(await self._request_json("GET", "/api/v1/cameras"))

    async def async_doorbell_snapshot(self, width: int, height: int) -> tuple[bytes, str]:
        """Read a bounded in-memory video frame without starting or answering media.

        The agent delivers the image in exactly the given size.
        """

        return await self._request_bytes(
            "GET",
            f"/api/v1/video/doorbell/snapshot?width={int(width)}&height={int(height)}",
            max_bytes=1200 * 1024,
        )

    async def async_scoped_video_snapshot(self, origin: MediaOrigin) -> tuple[bytes, int]:
        """Read a complete IDR from an already-playing exact source."""
        fields = origin.fields()
        if fields is None or len(fields) != 1:
            raise ValueError("Invalid scoped video source")
        if "unit_id" in fields:
            route, source = "outdoor-units", fields["unit_id"]
        else:
            route, source = "cameras", fields["source_id"]
        return await self._async_video_idr(f"/api/v1/{route}/{source}/video/snapshot")

    async def async_ring_high_snapshot(self) -> tuple[bytes, int]:
        """Read the already-active station ring's High frame."""
        return await self._async_video_idr("/api/v1/video/doorbell/snapshot/high")

    async def _async_video_idr(self, path: str) -> tuple[bytes, int]:
        body, status, headers = await self._request_media("GET", path, max_bytes=MAX_SCOPED_SNAPSHOT_BYTES)
        generation = headers.get("X-C300X-Video-Generation", "")
        if (status != 200 or not body
                or headers.get("Content-Type", "").partition(";")[0].strip().lower() != "video/h264"
                or not re.fullmatch(r"[0-9]{1,20}", generation)
                or not 0 < int(generation) < 2**64):
            raise C300XAgentApiResponseError("Invalid video snapshot response")
        return body, int(generation)

    async def async_doorbell_video_status(self) -> DoorbellVideoStatus:
        """Return doorbell video availability and bridge status."""

        data = await self._request_json("GET", "/api/v1/video/doorbell/status")
        return normalize_doorbell_video(data)

    async def async_activate_doorbell_video(
        self, audio: bool = True, unit: str | None = None,
    ) -> dict[str, Any]:
        """Start or renew the native doorbell video call on demand.

        ``unit`` names the outdoor unit; without it the agent takes the
        current call's unit, else the default unit. A unit the station cannot
        view raises C300XUnitVideoUnsupportedError.
        """

        body: dict[str, Any] = {"audio": bool(audio)}
        if unit is not None:
            body["unit"] = unit
        try:
            data = await _when_unit_known(lambda: self._request_json(
                "POST",
                "/api/v1/video/doorbell/actions/activate",
                json_data=body,
            ))
        except C300XAgentApiConnectionError as err:
            if "HTTP 409" not in str(err) or "external_session_active" not in str(err):
                raise
            status = await self.async_doorbell_video_status()
            if not _doorbell_video_has_ring_call(status):
                raise
            return {
                "ok": True,
                "audio": bool(audio),
                "ring_active": True,
                "status": status,
            }
        return _ok_response(data)

    async def async_set_doorstation_audio_level(
        self,
        door_level_db: int,
        fine_gain_db: int,
        hum_filter: str,
        hum_notch: dict[str, int] | None,
    ) -> dict[str, Any]:
        """Set the door level, fine adjustment, hum filter and learned notches of the door station's sound."""

        data = await self._request_json(
            "POST",
            "/api/v1/video/doorbell/audio",
            json_data={
                "door_level_db": int(door_level_db),
                "fine_gain_db": int(fine_gain_db),
                "hum_filter": str(hum_filter),
                "hum_notch": (
                    None if hum_notch is None
                    else {"step_mhz": int(hum_notch["step_mhz"]), "top_hz": int(hum_notch["top_hz"])}
                ),
            },
        )
        return _ok_response(data)

    async def async_learn_doorstation_hum(self, seconds: int) -> dict[str, Any]:
        """Start learning the hum of the door station's sound; the agent opens and ends the sound itself.

        A call or another learning on the station raises C300XStationBusyError.
        """

        data = await self._request_json(
            "POST",
            "/api/v1/video/doorbell/audio/actions/learn-hum",
            json_data={"seconds": int(seconds)},
        )
        return _ok_response(data)

    async def async_doorstation_hum_learning(self) -> dict[str, Any]:
        """Return the hum learning: its state (idle, running, done or failed), error and result."""

        data = await self._request_json("GET", "/api/v1/video/doorbell/audio/hum-learning")
        learning = data.get("hum_learning") if isinstance(data, dict) else None
        return learning if isinstance(learning, dict) else {}

    async def async_stop_doorbell_video(self) -> dict[str, Any]:
        """Stop the native doorbell video call."""

        data = await self._request_json(
            "POST",
            "/api/v1/video/doorbell/actions/stop",
        )
        return _ok_response(data)

    async def async_doorbell_call_status(self) -> RingCallStatus:
        """Return the native doorbell ring-call control status."""

        data = await self._request_json("GET", "/api/v1/calls/doorbell/status")
        return normalize_doorbell_call(data)

    async def async_outdoor_units(self) -> OutdoorUnitsPayload:
        """Return the station's outdoor units (agent API 2)."""

        return normalize_outdoor_units(await self._request_json("GET", "/api/v1/outdoor-units"))

    async def async_calls(self) -> CallsPayload:
        """Return the live calls and those ended in the last minute (agent API 2)."""

        return normalize_calls(await self._request_json("GET", "/api/v1/calls"))

    async def async_capture_ring_action(
        self, call_id: str, unit: str | None, press_seq: int, action: Literal["answer", "hangup"],
    ) -> dict[str, Any]:
        """Act only if the exact recorded press is still current at the station."""
        payload: dict[str, Any] = {"press_seq": press_seq}
        if unit is not None:
            payload["unit"] = unit
        return _ok_response(await self._request_json(
            "POST", f"/api/v1/calls/{quote(call_id, safe='')}/actions/{action}-capture",
            json_data=payload,
        ))

    async def async_answer_doorbell_call(
        self, call_id: str | None = None, *, unit: str | None = None,
    ) -> dict[str, Any]:
        """Answer a ring call locally; without ``call_id`` the current call.

        With ``unit`` only a call of that unit, also with ``call_id``; while
        the ringing unit is not known yet, asked again until it is.
        Raises C300XCallNotCurrentError when that call is not the current one,
        or is an on-demand view, which has nothing to answer.
        """

        return await self._call_action(call_id, "answer", unit)

    async def async_hangup_doorbell_call(
        self, call_id: str | None = None, *, unit: str | None = None,
    ) -> dict[str, Any]:
        """Hang up a call; without ``call_id`` the current call (of ``unit``).

        The current call is an on-demand view when no ring is live; its
        hang-up stops the view. A call the agent holds no leg of (answered on
        the station, a view of the display, a ring without the agent's leg)
        is refused: C300XStationBusyError or C300XRingCallNotActiveError.
        """

        return await self._call_action(call_id, "hangup", unit)

    async def async_call_action_target(
        self, call_id: str | None, action: str, *, unit: str | None = None,
    ) -> str:
        """Return the call ``action`` (answer, hangup) goes to; nothing is sent.

        That is ``call_id`` or the current call, and only when it is the
        current call, of ``unit`` when given; else C300XCallNotCurrentError.
        A hang-up of a call the agent holds no leg of raises what the agent
        would answer: C300XRingCallNotActiveError while it rings, else
        C300XStationBusyError. While the ringing unit is not known yet,
        asked again until it is.
        """

        return await _when_unit_known(lambda: self._action_call_id(call_id, action, unit))

    async def _call_action(self, call_id: str | None, action: str, unit: str | None) -> dict[str, Any]:
        if call_id is None or unit is not None:
            call_id = await self.async_call_action_target(call_id, action, unit=unit)
        data = await self._request_json(
            "POST", f"/api/v1/calls/{quote(call_id, safe='')}/actions/{action}",
        )
        return _ok_response(data)

    async def _action_call_id(self, call_id: str | None, action: str, unit: str | None) -> str:
        """The call an action goes to; for a unit target only a call of that unit.

        While the current call is a ring whose unit is not known yet this
        raises C300XCallUnitPendingError, as the agent does for unlock and
        video, so the caller asks again until the station names the unit.
        """

        calls = await self.async_calls()
        current = calls["current_call_id"]
        wanted = call_id if call_id is not None else current
        if wanted is None:
            raise C300XCallNotCurrentError("no current call", None)
        call = next((call for call in calls["calls"] if call.call_id == wanted), None)
        if (unit is not None and call is not None and wanted == current and call.kind == "ring"
                and call.unit is None and call.attribution == "pending"):
            raise C300XCallUnitPendingError("the ringing unit is not known yet", _UNIT_PENDING_MAX_MS)
        if wanted != current or (unit is not None and (call is None or call.unit != unit)):
            # Over, not the current call, or another unit's: the agent refuses it too.
            raise C300XCallNotCurrentError("the call is not current or not this unit's", current)
        if call_id is None and action == "answer" and call is not None and call.kind == "view":
            raise C300XCallNotCurrentError("the current call is a view", current)
        if action == "hangup" and call is not None and not call.can_hangup:
            # The station, the display or the app holds it: the agent refuses it too.
            if call.state == "ringing":
                raise C300XRingCallNotActiveError("the agent has no ring leg of the ringing call")
            raise C300XStationBusyError("the station holds the call")
        return wanted

    async def async_unlock_call(self, unit: str, call_id: str) -> dict[str, Any]:
        """Open only the door confirmed for this live ring; never retry as an idle press."""
        data = await self._request_json(
            "POST", f"/api/v1/outdoor-units/{quote(unit, safe='')}/actions/unlock-call",
            json_data={"call_id": call_id},
        )
        return _ok_response(data)

    async def async_unlock_outdoor_unit(
        self, unit_id: str = "current", call_id: str | None = None,
    ) -> dict[str, Any]:
        """Open the lock of one outdoor unit (``current``: the calling unit).

        Right after a ring the calling unit is not known yet: the request is
        repeated until it is, never sent to another unit's lock.
        """

        data = await _when_unit_known(lambda: self._request_json(
            "POST",
            f"/api/v1/outdoor-units/{quote(unit_id, safe='')}/actions/unlock",
            json_data={"call_id": call_id} if call_id else None,
        ))
        return _ok_response(data)

    async def async_unlock_recorded_ring(self, unit: str, call_id: str, press_seq: int) -> dict[str, Any]:
        """Unlock only the same confirmed physical press as the recording."""
        data = await self._request_json(
            "POST", f"/api/v1/outdoor-units/{quote(unit, safe='')}/actions/unlock-recorded-ring",
            json_data={"call_id": call_id, "press_seq": press_seq},
        )
        return _ok_response(data)

    async def async_home_call_status(self) -> HomeCallStatus:
        """Return the local Home Call status."""

        data = await self._request_json("GET", "/api/v1/calls/home/status")
        return normalize_home_call(data)

    async def async_start_home_call(
        self,
        duration_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Start a local SIP/SRTP Home Call to the C300X."""

        payload: dict[str, Any] = {}
        if duration_seconds is not None:
            payload["duration_seconds"] = int(duration_seconds)
        data = await self._request_json(
            "POST",
            "/api/v1/calls/home/actions/start",
            json_data=payload,
        )
        return _ok_response(data)

    async def async_stop_home_call(self) -> dict[str, Any]:
        """Stop the local SIP/SRTP Home Call."""

        data = await self._request_json(
            "POST",
            "/api/v1/calls/home/actions/stop",
        )
        return _ok_response(data)

    async def async_video_resolution(
        self, *, live_high: bool | None = None, ring_high: bool | None = None,
    ) -> dict[str, Any]:
        """Read High or Low of the views the station offers, or save the ones given."""
        changes = {
            key: value for key, value in (("live_high", live_high), ("ring_high", ring_high)) if value is not None
        }
        return cast("dict[str, Any]", await self._request_json(
            "POST" if changes else "GET",
            "/api/v1/maintenance/video-resolution",
            json_data=changes or None,
            extra_headers=self._maintenance_headers(),
        ))

    async def async_camera_quality(
        self, *, bitrate_kbps: int | None = None, fps: int | None = None, size: str | None = None,
        reboot: bool = True, low: bool = False,
    ) -> dict[str, Any]:
        """Read bit rate, frame rate and size of the camera stream, or save new ones.

        The device uses saved values after a restart, which the agent starts
        right away unless ``reboot`` is false, as for the audio codec.
        """

        changes = {
            key: value
            for key, value in (("bitrate_kbps", bitrate_kbps), ("fps", fps), ("size", size))
            if value is not None
        }
        return cast(
            "dict[str, Any]",
            await self._request_json(
                "POST" if changes else "GET",
                "/api/v1/maintenance/camera-quality/low" if low else "/api/v1/maintenance/camera-quality",
                json_data=(
                    {"confirm": "apply_camera_quality", **changes, "reboot": reboot}
                    if changes else None
                ),
                extra_headers=self._maintenance_headers(),
                request_timeout=max(self._timeout, _RESTART_WRITE_TIMEOUT) if changes else None,
            ),
        )

    async def async_audio_codec_status(self) -> dict[str, Any]:
        """Return the device audio-codec state (speex|pcmu|partial)."""

        return cast(
            "dict[str, Any]",
            await self._request_json(
                "GET",
                "/api/v1/maintenance/audio-codec",
                extra_headers=self._maintenance_headers(),
            ),
        )

    async def async_apply_audio_codec(self, *, reboot: bool = True) -> dict[str, Any]:
        """Switch the device to native PCMU (patches config; reboots to apply)."""

        return cast(
            "dict[str, Any]",
            await self._request_json(
                "POST",
                "/api/v1/maintenance/audio-codec/actions/apply",
                json_data={"confirm": "apply_audio_codec_patch", "reboot": reboot},
                extra_headers=self._maintenance_headers(),
                request_timeout=max(self._timeout, _RESTART_WRITE_TIMEOUT),
            ),
        )

    async def async_restore_audio_codec(self, *, reboot: bool = True) -> dict[str, Any]:
        """Switch the device to Speex (patches config; reboots to apply)."""

        return cast(
            "dict[str, Any]",
            await self._request_json(
                "POST",
                "/api/v1/maintenance/audio-codec/actions/restore",
                json_data={"confirm": "restore_audio_codec_patch", "reboot": reboot},
                extra_headers=self._maintenance_headers(),
                request_timeout=max(self._timeout, _RESTART_WRITE_TIMEOUT),
            ),
        )

    async def async_announcement_status(self) -> dict[str, Any]:
        """Return whether a sound is playing and how the last one ended."""

        return cast("dict[str, Any]", await self._request_json("GET", "/api/v1/announcements"))

    async def async_play_announcement(self, sound: bytes, volume: int) -> dict[str, Any]:
        """Send a sound file (WAV, 8000 Hz, 16 bit) and play it over the speaker.

        The agent takes a request body of a few kilobytes, so the file goes
        in pieces, in order.

        A request that got no answer (the connection closed or timed out) is
        made up for, _ANNOUNCEMENT_RETRIES times for one sound; a refusal of
        the agent is raised at once. The agent appends a piece only at the
        end of its file, so after a lost piece the file is sent again from
        its start, which makes a new file. A play without an answer may have
        started the sound: the status tells, and only an agent that neither
        plays nor switches its speaker off is asked to play again. It removes
        the file after a sound, so that second play cannot play it twice.
        """

        left = _ANNOUNCEMENT_RETRIES
        while True:
            try:
                await self._async_send_announcement(sound)
                break
            except C300XAgentApiConnectionError as err:
                if left == 0 or not _got_no_answer(err):
                    raise
            left -= 1
            await asyncio.sleep(_ANNOUNCEMENT_RETRY_SECONDS)
        while True:
            try:
                return cast(
                    "dict[str, Any]",
                    await self._request_json(
                        "POST", "/api/v1/announcements/actions/play", json_data={"volume": volume},
                    ),
                )
            except C300XAgentApiConnectionError as err:
                if left == 0 or not _got_no_answer(err):
                    raise
                unanswered = err
            while True:
                left -= 1
                await asyncio.sleep(_ANNOUNCEMENT_RETRY_SECONDS)
                try:
                    status = await self.async_announcement_status()
                    break
                except C300XAgentApiConnectionError as err:
                    if left == 0 or not _got_no_answer(err):
                        # Whether it plays is not known: the play is not sent again.
                        raise unanswered from err
            if status.get("playing") is True or status.get("busy") is True:
                return status

    async def _async_send_announcement(self, sound: bytes) -> None:
        """Write the sound to the agent's file, piece by piece from its start."""

        for offset in range(0, len(sound), _ANNOUNCEMENT_PIECE):
            piece = base64.b64encode(sound[offset:offset + _ANNOUNCEMENT_PIECE]).decode()
            await self._request_json(
                "POST", "/api/v1/announcements/audio", json_data={"offset": offset, "data": piece},
            )

    async def async_stop_announcement(self) -> dict[str, Any]:
        """End the sound that is playing."""

        return cast(
            "dict[str, Any]",
            await self._request_json("POST", "/api/v1/announcements/actions/stop", json_data={}),
        )
