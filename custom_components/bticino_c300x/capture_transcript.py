"""Write down what a visitor says in a ring recording.

With a speech-to-text entity chosen in the settings, the sound of a finished
ring recording is transcribed once, beside the ring and outside the capture
lock. The text is kept with the visit in the journal and in the recording's
metadata file; the capture action hands it to its caller.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from homeassistant.util.file import write_utf8_file_atomic

from .const import DOMAIN
from .entry_config import stt_entity
from .stt_transcribe import (
    TranscriptionFailed,
    async_transcribe_pcm,
    read_capture_pcm,
)

_LOGGER = logging.getLogger(__name__)


def _add_to_metadata(path: Path, capture_id: str, text: str, at: float) -> None:
    """Add the text to the metadata file of exactly this recording."""

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("capture_id") != capture_id:
        raise ValueError("metadata belongs to another recording")
    data.update(transcript=text, transcribed_at=at)
    write_utf8_file_atomic(str(path), json.dumps(data, indent=2, sort_keys=True) + "\n", private=True)


class RingTranscriber:
    """One transcription per ring recording, stored with its visit."""

    def __init__(self, hass: Any, entry: Any, journal: Any) -> None:
        self.hass = hass
        self.entry = entry
        self.journal = journal
        self.tasks: set[asyncio.Task[dict[str, Any] | None]] = set()
        self._warned: set[str] = set()
        self.closed = False

    def start(self, metadata: Mapping[str, Any]) -> asyncio.Task[dict[str, Any] | None] | None:
        """Start the one transcription of a finished ring recording that has sound."""

        entity = stt_entity(self.entry)
        wav, capture_id = metadata.get("raw_wav_path"), metadata.get("capture_id")
        if (self.closed or entity is None or metadata.get("capture_mode") != "ring"
                or metadata.get("entry_id") != self.entry.entry_id
                or not isinstance(wav, str) or not wav or not isinstance(capture_id, str)
                or "transcript" in metadata):
            return None
        task: asyncio.Task[dict[str, Any] | None] = self.entry.async_create_background_task(
            self.hass, self._transcribe(entity, dict(metadata)), f"{DOMAIN}_ring_transcript_{capture_id}",
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def _transcribe(self, entity: str, metadata: dict[str, Any]) -> dict[str, Any] | None:
        try:
            pcm = await self.hass.async_add_executor_job(read_capture_pcm, Path(metadata["raw_wav_path"]))
            text = await async_transcribe_pcm(self.hass, entity, pcm)
        except TranscriptionFailed as err:
            self._failed(err.cause)
            return None
        self._warned.clear()
        if text is None or self.closed:
            # Nobody spoke: there is nothing to keep.
            return None
        at = time.time()
        try:
            await self.hass.async_add_executor_job(
                _add_to_metadata, Path(metadata["metadata_path"]), metadata["capture_id"], text, at,
            )
        except (KeyError, OSError, TypeError, ValueError):
            # The run directory is gone or was replaced; the journal still keeps the text.
            _LOGGER.debug("C300X ring transcript not added to the capture metadata", exc_info=True)
        if self.journal is not None and not self.closed:
            visit = self.journal.clip_visit(Path(str(metadata.get("output_path") or "")).name)
            if visit is not None:
                self.journal.set_transcript(visit, text, at)
        return {"transcript": text, "transcribed_at": at}

    def _failed(self, cause: str) -> None:
        """Warn once per cause until a transcription succeeds again; never the sound or a path."""

        if cause not in self._warned and not self.closed:
            self._warned.add(cause)
            _LOGGER.warning("C300X ring recording could not be transcribed (%s)", cause)

    def close(self) -> None:
        self.closed = True
        for task in self.tasks:
            task.cancel()


async def async_with_transcript(hass: Any, entry: Any, metadata: dict[str, Any]) -> dict[str, Any]:
    """Return the capture result with what was said in it, once the entity has answered.

    The transcription is the entry's own background task: a caller that stops
    waiting does not stop it, and the text still reaches the journal.
    """

    # The snapshot manager imports this module.
    from .snapshots import get_snapshots

    manager = get_snapshots(hass, entry.entry_id)
    transcriber = getattr(manager, "transcriber", None)
    task = transcriber.start(metadata) if transcriber is not None else None
    if task is None:
        return metadata
    try:
        heard = await asyncio.shield(task)
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if task.cancelled() and current is not None and not current.cancelling():
            # The entry was unloaded while the entity was asked.
            return metadata
        raise
    return metadata if heard is None else {**metadata, **heard}
