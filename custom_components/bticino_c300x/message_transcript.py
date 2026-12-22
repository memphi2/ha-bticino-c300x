"""Write down what is said in the latest answering-machine video message.

With a speech-to-text entity chosen in the settings, the sound of a new
message is transcribed once. The text is kept per message in Home Assistant,
so a restart does not send the same message again, and the video-message
sensor names it for the latest message.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api_errors import C300XAgentApiError
from .capabilities import answering_machine_messages_supported
from .const import DOMAIN, SIGNAL_VIDEO_MESSAGES_CHANGED
from .entry_config import stt_entity
from .media_audio import message_pcm
from .stt_transcribe import TranscriptionFailed, async_transcribe_pcm, transcript_text
from .validation_patterns import VIDEO_MESSAGE_ID_RE
from .video_messages import latest_video_message

DATA_MESSAGE_TRANSCRIPTS = "message_transcripts"
MAX_MESSAGES = 50
_LOGGER = logging.getLogger(__name__)


def _store(hass: Any, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.message_transcripts.{entry_id}", private=True, atomic_writes=True)


def message_stamp(message: dict[str, Any]) -> list[Any]:
    """What tells a message from a later one the station stores under the same id."""

    return [message.get("unix_time"), message.get("media_size")]


def _validated(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    message_id, stamp, text, at = raw.get("id"), raw.get("stamp"), raw.get("text"), raw.get("at")
    if (not isinstance(message_id, str) or not VIDEO_MESSAGE_ID_RE.fullmatch(message_id)
            or not isinstance(stamp, list) or len(stamp) != 2
            or any(part is not None and type(part) is not int for part in stamp)
            or (text is not None and (not isinstance(text, str) or transcript_text(text) != text))
            or (type(at) is not int and type(at) is not float) or not 0 < at <= time.time() + 86400):
        return None
    return {"id": message_id, "stamp": stamp, "text": text, "at": at}


class MessageTranscripts:
    """One transcription per stored video message, kept per message id."""

    def __init__(self, hass: Any, entry: Any) -> None:
        self.hass = hass
        self.entry = entry
        self.store = _store(hass, entry.entry_id)
        # By message id: the text, or None when nobody spoke in the message.
        self.records: dict[str, dict[str, Any]] = {}
        self.task: asyncio.Task[None] | None = None
        self._tried: dict[str, list[Any]] = {}
        self._warned: set[str] = set()
        self.closed = False

    async def load(self) -> None:
        data = await self.store.async_load()
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            for raw in data["messages"][-MAX_MESSAGES:]:
                record = _validated(raw)
                if record is not None:
                    self.records[record["id"]] = record

    def transcript(self, message: dict[str, Any] | None) -> dict[str, Any] | None:
        """The record of exactly this message, not of an older one with its id."""

        record = self.records.get(str(message.get("id"))) if message is not None else None
        if record is None or message is None or record["stamp"] != message_stamp(message):
            return None
        return record

    @callback
    def messages_changed(self, entry_id: str) -> None:
        if entry_id == self.entry.entry_id:
            self.check()

    @callback
    def check(self, _event: Any = None) -> None:
        """Start the one transcription of the latest message, unless it is known or was tried."""

        entity = stt_entity(self.entry)
        runtime = getattr(self.entry, "runtime_data", None)
        messages = getattr(runtime, "answering_machine_messages", None)
        if (self.closed or entity is None or not getattr(self.hass, "is_running", True)
                or (self.task is not None and not self.task.done())
                or not isinstance(messages, dict) or messages.get("available") is False):
            return
        # Only a list read from the station says what it stores. Before the
        # first read, and after a subscription snapshot (counters with an empty
        # item list), the list has no read time: nothing is known to be deleted.
        if getattr(runtime, "answering_machine_messages_updated_at", None) is not None:
            self._forget_deleted(messages)
        message = latest_video_message(messages)
        if message is None or not VIDEO_MESSAGE_ID_RE.fullmatch(str(message.get("id"))):
            return
        message_id = str(message["id"])
        stamp = message_stamp(message)
        if self.transcript(message) is not None or self._tried.get(message_id) == stamp:
            return
        # One attempt per stored message, including failed attempts.
        self._tried[message_id] = stamp
        self.task = self.entry.async_create_background_task(
            self.hass, self._transcribe(entity, dict(message)), f"{DOMAIN}_message_transcript_{message_id}",
        )

    async def _transcribe(self, entity: str, message: dict[str, Any]) -> None:
        message_id = str(message["id"])
        try:
            content, _content_type = await self.entry.runtime_data.api.async_answering_machine_message_video(message_id)
            try:
                # Decoding is CPU work: never on the event loop.
                pcm = await self.hass.async_add_executor_job(message_pcm, content)
            except ImportError as err:
                raise TranscriptionFailed("pyav_missing") from err
            except (ValueError, OSError) as err:
                raise TranscriptionFailed("audio_unreadable") from err
            text = await async_transcribe_pcm(self.hass, entity, pcm) if pcm else None
        except C300XAgentApiError as err:
            self._failed(f"message_unavailable:{type(err).__name__}")
            self._check_next()
            return
        except TranscriptionFailed as err:
            self._failed(err.cause)
            self._check_next()
            return
        if self.closed:
            return
        self._warned.clear()
        self.records.pop(message_id, None)
        self.records[message_id] = {"id": message_id, "stamp": message_stamp(message), "text": text, "at": time.time()}
        for old in list(self.records)[:-MAX_MESSAGES]:
            del self.records[old]
        self.store.async_delay_save(self._payload, 1)
        # The sensor writes its state again; a message that came in meanwhile is next.
        async_dispatcher_send(self.hass, SIGNAL_VIDEO_MESSAGES_CHANGED, self.entry.entry_id)
        self._check_next()

    def _check_next(self) -> None:
        """A message that came in during this transcription is next, also after a failure."""

        if not self.closed:
            asyncio.get_running_loop().call_soon(self.check)

    def _forget_deleted(self, messages: dict[str, Any]) -> None:
        """Drop the text of a message the station no longer stores."""

        stored = {
            str(item.get("id")): message_stamp(item)
            for item in messages.get("messages", []) if isinstance(item, dict)
        }
        for key in tuple(self._tried):
            if stored.get(key) != self._tried[key]:
                del self._tried[key]
        gone = [key for key, record in self.records.items() if stored.get(key) != record["stamp"]]
        for key in gone:
            del self.records[key]
        if gone:
            self.store.async_delay_save(self._payload, 1)

    def _payload(self) -> dict[str, Any]:
        return {"messages": list(self.records.values())}

    def _failed(self, cause: str) -> None:
        """Warn once per cause until a transcription succeeds again; never the sound or the text."""

        if cause not in self._warned and not self.closed:
            self._warned.add(cause)
            _LOGGER.warning("C300X video message could not be transcribed (%s)", cause)

    def close(self) -> None:
        self.closed = True
        if self.task is not None:
            self.task.cancel()


def get_message_transcripts(hass: Any, entry_id: str) -> MessageTranscripts | None:
    found = getattr(hass, "data", {}).get(DOMAIN, {}).get(DATA_MESSAGE_TRANSCRIPTS, {}).get(entry_id)
    return found if isinstance(found, MessageTranscripts) else None


def latest_transcript_attributes(hass: Any, entry_id: str, latest: dict[str, Any] | None) -> dict[str, Any]:
    """What was said in the latest video message, for the video-message sensor."""

    transcripts = get_message_transcripts(hass, entry_id)
    record = transcripts.transcript(latest) if transcripts is not None else None
    return {
        "latest_message_transcript": record["text"] if record is not None else None,
        "latest_message_transcribed_at": (
            dt_util.utc_from_timestamp(record["at"]).isoformat() if record is not None else None
        ),
    }


async def async_setup_message_transcripts(hass: Any, entry: Any) -> None:
    """Keep the transcripts of an entry whose station stores video messages."""

    if not answering_machine_messages_supported(entry.runtime_data.capabilities):
        return
    transcripts = MessageTranscripts(hass, entry)
    try:
        await transcripts.load()
    except Exception:  # noqa: BLE001 - an unreadable store only costs one more transcription
        _LOGGER.warning("Could not load C300X video message transcripts", exc_info=True)
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_MESSAGE_TRANSCRIPTS, {})[entry.entry_id] = transcripts
    unsubscribe = async_dispatcher_connect(hass, SIGNAL_VIDEO_MESSAGES_CHANGED, transcripts.messages_changed)
    waiting: list[Any] = []
    if not hass.is_running:
        # The speech-to-text entity may be set up after this integration.
        @callback
        def started(_event: Any) -> None:
            waiting.clear()
            transcripts.check()

        waiting.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started))

    def unload() -> None:
        unsubscribe()
        for cancel in waiting:
            cancel()
        transcripts.close()
        if hass.data[DOMAIN][DATA_MESSAGE_TRANSCRIPTS].get(entry.entry_id) is transcripts:
            del hass.data[DOMAIN][DATA_MESSAGE_TRANSCRIPTS][entry.entry_id]

    entry.async_on_unload(unload)


async def async_remove_message_transcripts(hass: Any, entry_id: str) -> None:
    """Remove the stored transcripts of a removed entry."""

    await _store(hass, entry_id).async_remove()
