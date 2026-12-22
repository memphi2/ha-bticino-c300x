"""The station's speaker: one sound after the other, for every entity that plays on it."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from homeassistant.components import media_source
from homeassistant.components.media_player.browse_media import (
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .announcements import (
    ANNOUNCEMENT_DEFAULT_VOLUME,
    announcement_seconds,
    announcement_volume,
    async_sound_for_device,
)
from .api import C300XAgentApiError
from .entry_types import BticinoC300XConfigEntry

if TYPE_CHECKING:
    from .api import C300XAgentApi

_LOGGER = logging.getLogger(__name__)
# The agent says within moments whether the device let it have the speaker.
_START_POLL_SECONDS = 0.1
_START_SECONDS = 10
_POLL_SECONDS = 0.5
# Longer than the agent lets a sound run: its length and 30 seconds.
_END_MARGIN_SECONDS = 50
# The agent switches the speaker off after a sound before it takes the next;
# a sound it still holds, for example from before a reload, is waited for too.
_BUSY_WAIT_SECONDS = 180
# How often the agent is asked meanwhile: the waiting sound still starts soon
# after the speaker is free. An agent that gives no answer is asked less often.
_BUSY_POLL_SECONDS = 2.0
_NO_ANSWER_POLL_SECONDS = 5.0
# Conversions running at the same time.
_CONVERSIONS = 2
_PLAYING = "playing"
# Playing, but the device has not let the agent have its speaker yet.
_STARTING = "starting"
_NOT_OVER = (_PLAYING, _STARTING, None)
_RESULT_ERRORS = {
    "device_busy": "The C300X is using its speaker (call, ring or message); nothing was played",
    "sound_path_failed": "The C300X could not switch its speaker on",
    "play_failed": "The C300X could not play the sound",
    "failed": "The C300X announcement ended unexpectedly",
}
# The sound was played to its end.
SPEAKER_RESULT_PLAYED = "played"


def media_url_for_ffmpeg(hass: HomeAssistant, media_id: str) -> str:
    """Address ffmpeg on the Home Assistant host fetches the media from.

    Media of Home Assistant itself is fetched over its internal address,
    or over the loopback where there is none, never through the external one.
    """

    url = async_process_play_media_url(hass, media_id, allow_relative_url=True)
    if not url.startswith("/"):
        return url
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, allow_ip=True)
    except NoURLAvailableError:
        api = hass.config.api
        if api is None:
            raise HomeAssistantError("The address of Home Assistant is unknown") from None
        base = f"{'https' if api.use_ssl else 'http'}://127.0.0.1:{api.port}"
    return f"{base}{url}"


def _log_error(started: asyncio.Future[str | None]) -> None:
    if started.result() is not None:
        _LOGGER.warning("%s", started.result())


def speaker_queue(entry: BticinoC300XConfigEntry) -> SpeakerQueue:
    """The speaker of the entry's station, which exists where the agent can play sound."""

    queue = entry.runtime_data.speaker_queue
    if queue is None:
        raise HomeAssistantError("The C300X cannot play sound")
    return queue


class SpeakerQueue:
    """Plays one sound after the other; a door call always takes the speaker.

    It lives as long as the entry is loaded, whichever entities use it.
    `volume` (0..1) is used for the next sound, a playing one keeps its own.
    `playing` and `last_result` tell what the speaker does and how the last
    sound ended; listeners are called when either changes. `mic` says that
    the agent has the station's microphone, which shares the sound path: it
    takes no sound while it listens.
    """

    def __init__(self, hass: HomeAssistant, api: C300XAgentApi, *, mic: bool = False) -> None:
        self._hass = hass
        self._api = api
        self._mic = mic
        self.volume = ANNOUNCEMENT_DEFAULT_VOLUME
        self.playing = False
        self.last_result = ""
        self._listeners: list[Callable[[], None]] = []
        self._converting = asyncio.Semaphore(_CONVERSIONS)
        self._sound: asyncio.Task[None] | None = None
        # Done once the last request has handed its sound over or given up: one
        # sound at a time, as the agent holds a single file, and in the order
        # they were asked for, whichever is converted first.
        self._last_request: asyncio.Future[None] | None = None
        self._closed = False

    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call the listener when `playing` or `last_result` changes; returns how to end that."""

        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def close(self) -> None:
        """Stop following the playing sound and refuse the ones that still wait.

        Called once, when the entry is unloaded: the next setup makes a new queue.
        """

        self._closed = True
        if self._sound is not None:
            self._sound.cancel()

    async def async_play(self, media_id: str, *, entity_id: str, stop_on_cancel: bool = False) -> asyncio.Future[str]:
        """Play speech or another sound once the one before it is over.

        `media_id` is a media source id, an address or a path of Home
        Assistant; `entity_id` names the entity that plays it. Returns once
        the sound plays, with a future that gets how it ended; raises
        HomeAssistantError where it was not played.

        The sound is played and followed by a task of its own, so a caller that
        gives up does not leave a sound playing that the speaker no longer knows.
        """

        before, handed = self._last_request, self._hass.loop.create_future()
        self._last_request = handed
        try:
            if media_source.is_media_source_id(media_id):
                media_id = (
                    await media_source.async_resolve_media(self._hass, media_id, entity_id)
                ).url
            async with self._converting:
                sound = await async_sound_for_device(media_url_for_ffmpeg(self._hass, media_id))
            if before is not None:
                await asyncio.wait({before})
            if self._sound is not None:
                await asyncio.wait({self._sound})
            if self._closed:
                raise HomeAssistantError("The C300X speaker was removed; nothing was played")
            started: asyncio.Future[str | None] = self._hass.loop.create_future()
            over: asyncio.Future[str] = self._hass.loop.create_future()
            self._sound = self._hass.async_create_background_task(
                self._async_sound(sound, started, over), f"{entity_id} announcement",
            )
        finally:
            # One that gives up early still keeps its place until the one before has its turn.
            if before is None or before.done():
                handed.set_result(None)
            else:
                before.add_done_callback(lambda _before: handed.set_result(None))
        try:
            error = await asyncio.shield(started)
        except asyncio.CancelledError:
            # Nobody waits for the answer any more: the log still gets it.
            if stop_on_cancel:
                await asyncio.wait({started})
                if started.result() is None and not over.done():
                    await self.async_stop()
            else:
                started.add_done_callback(_log_error)
            raise
        if error is not None:
            raise HomeAssistantError(error)
        return over

    async def async_play_and_wait(self, media_id: str, *, entity_id: str, stop_on_cancel: bool = False) -> str:
        """Play a sound like `async_play` and wait until it is over.

        Returns how it ended: SPEAKER_RESULT_PLAYED, or for example "preempted"
        by a door call, "stopped" or "unknown". Raises HomeAssistantError where
        it was not played. By default cancellation leaves the sound playing.
        """

        over = await self.async_play(media_id, entity_id=entity_id, stop_on_cancel=stop_on_cancel)
        try:
            return await asyncio.shield(over)
        except asyncio.CancelledError:
            if stop_on_cancel and not over.done():
                await self.async_stop()
            raise

    async def async_stop(self) -> None:
        """End the playing sound."""

        try:
            await self._api.async_stop_announcement()
        except C300XAgentApiError as err:
            raise HomeAssistantError(f"C300X announcement was not stopped: {err}") from err

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def _async_check(self) -> str | None:
        """'starting', 'playing', how the sound ended, or None when the agent gave no answer."""

        try:
            status = await self._api.async_announcement_status()
        except C300XAgentApiError:
            return None
        if not isinstance(status, dict):
            return None
        if status.get("playing") is True:
            return _PLAYING if status.get("started") is True else _STARTING
        # The sound is over once the agent tells how, also while it still
        # switches the speaker off, which after a door call takes a while.
        result = status.get("result")
        if isinstance(result, str) and result:
            return result
        # Not playing and no result: the agent was restarted, the sound is gone.
        return "unknown"

    async def _async_until_free(self) -> None:
        """Wait until the agent has switched the speaker off after the last sound.

        Where it has the microphone, also until that no longer listens and
        its sound path is set back: the agent refuses a sound until then.
        """

        deadline = time.monotonic() + _BUSY_WAIT_SECONDS
        while time.monotonic() < deadline:
            try:
                status = await self._api.async_announcement_status()
            except C300XAgentApiError:
                status = None
            if not isinstance(status, dict):
                await asyncio.sleep(_NO_ANSWER_POLL_SECONDS)
                continue
            if status.get("busy") is False and await self._async_mic_free():
                return
            await asyncio.sleep(_BUSY_POLL_SECONDS)

    async def _async_mic_free(self) -> bool:
        """False while the microphone is busy or the agent does not say; True without one."""

        if not self._mic:
            return True
        try:
            return not (await self._api.async_mic_status())["busy"]
        except C300XAgentApiError:
            return False

    def _finish(self, result: str, over: asyncio.Future[str]) -> None:
        self.last_result = result
        self.playing = False
        if not over.done():
            over.set_result(result)
        if not self._closed:
            self._notify()

    async def _async_upload(self, sound: bytes) -> None:
        """Hand the sound to the agent; one it still holds is waited for once."""

        volume = announcement_volume(self.volume or ANNOUNCEMENT_DEFAULT_VOLUME)
        try:
            await self._api.async_play_announcement(sound, volume)
            return
        except C300XAgentApiError as err:
            if "announcement_busy" not in str(err):
                raise
        await self._async_until_free()
        await self._api.async_play_announcement(sound, volume)

    async def _async_until_over(self, sound: bytes, started: asyncio.Future[str | None]) -> str | None:
        """Follow a sound the agent took until it is over, or until its deadline."""

        deadline = time.monotonic() + announcement_seconds(sound) + _END_MARGIN_SECONDS
        start_deadline = time.monotonic() + _START_SECONDS
        result: str | None = _STARTING
        # The device lets the agent have its speaker, or the sound ends at once.
        while result in (_STARTING, None) and time.monotonic() < start_deadline:
            await asyncio.sleep(_START_POLL_SECONDS)
            result = await self._async_check()
        if result in _NOT_OVER:
            # Started, or the agent did not answer for long: it plays as far as is known.
            self.playing = True
            self._notify()
            started.set_result(None)
        while result in _NOT_OVER and time.monotonic() < deadline:
            await asyncio.sleep(_POLL_SECONDS)
            result = await self._async_check()
        return result

    async def _async_sound(
        self, sound: bytes, started: asyncio.Future[str | None], over: asyncio.Future[str],
    ) -> None:
        """Play one sound and follow it until the device says it is over.

        `started` gets None once the sound plays, or why it was not played;
        `over` gets how it ended. A status read that fails is tried again; the
        agent ends every sound by the deadline, so after it the sound is over
        whatever the answer.
        """

        result: str | None = None
        try:
            try:
                await self._async_upload(sound)
            except C300XAgentApiError as err:
                # During a door call the agent starts no sound at all.
                if "announcement_device_busy" not in str(err):
                    self._finish("not_played", over)
                    started.set_result(f"C300X announcement was not played: {err}")
                    return
                result = "device_busy"
            else:
                result = await self._async_until_over(sound, started)
        except asyncio.CancelledError:
            if not started.done():
                started.set_result("The C300X speaker was removed while the sound started")
            self._finish("unknown", over)
            raise
        except Exception:
            _LOGGER.exception("Playing the C300X announcement failed")
            result = "failed"
        if result is None or result in _NOT_OVER:
            result = "unknown"
        self._finish(result, over)
        error = _RESULT_ERRORS.get(result)
        if not started.done():
            started.set_result(error)
        elif error is not None:
            _LOGGER.warning("%s", error)
