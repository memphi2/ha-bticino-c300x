"""Answering-machine message service use cases."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from ..message_refresh import async_answering_machine_messages
from ..video_messages import latest_video_message_id, video_message_media_source_id
from .common import (
    async_play_media,
    ensure_stored_media_supported,
    latest_item_id_for_entry,
)

MEDIA_TYPE_VIDEO = "video"


class MessagesUseCase:
    """Play C300X answering-machine video messages."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self._hass = hass
        self._entry = entry

    async def play_latest_video_message(self, media_player_entity_id: str) -> None:
        """Play the latest video message on a media player."""

        ensure_stored_media_supported(self._entry, "video")
        message_id = await self._latest_video_message_id()
        await async_play_media(
            self._hass,
            media_player_entity_id,
            media_content_id=video_message_media_source_id(
                self._entry.entry_id,
                message_id,
            ),
            media_content_type=MEDIA_TYPE_VIDEO,
        )

    async def _latest_video_message_id(self) -> str:
        return await latest_item_id_for_entry(
            self._entry,
            cache_attr="answering_machine_messages",
            refresh=lambda: async_answering_machine_messages(
                self._entry,
                force_refresh=True,
            ),
            latest=latest_video_message_id,
            unavailable_error="video_message_not_available",
        )
