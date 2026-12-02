"""The device speaker as a media player: a target for text-to-speech and sounds."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Self

from homeassistant.components import media_source
from homeassistant.components.media_player import MediaPlayerEntity
from homeassistant.components.media_player.browse_media import BrowseMedia
from homeassistant.components.media_player.const import (
    MediaPlayerDeviceClass,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity

from .entity import C300XEntity, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .speaker_queue import speaker_queue


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the speaker where the agent can play sound."""

    if supports_capability(entry, "announcements"):
        async_add_entities([C300XSpeaker(entry)])


@dataclass
class _SpeakerData(ExtraStoredData):
    """The volume, kept even while the entity was unavailable."""

    volume: float

    def as_dict(self) -> dict[str, Any]:
        return {"volume": self.volume}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self | None:
        volume = data.get("volume")
        if isinstance(volume, (int, float)) and not isinstance(volume, bool) and 0 < volume <= 1:
            return cls(float(volume))
        return None


class C300XSpeaker(C300XEntity, MediaPlayerEntity, RestoreEntity):
    """The station's speaker queue as a media player."""

    _attr_should_poll = False
    _attr_translation_key = "speaker"
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_media_content_type = MediaType.MUSIC
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.VOLUME_SET
    )

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "speaker")
        self._queue = speaker_queue(entry)
        self._unlisten: Callable[[], None] | None = None

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.PLAYING if self._queue.playing else MediaPlayerState.IDLE

    @property
    def volume_level(self) -> float:
        return self._queue.volume

    async def async_added_to_hass(self) -> None:
        # Home Assistant adds the same entity again after its id was renamed.
        self._queue.open()
        if self._unlisten is None:
            self._unlisten = self._queue.async_add_listener(self.async_write_ha_state)
        await super().async_added_to_hass()
        data = await self.async_get_last_extra_data()
        saved = _SpeakerData.from_dict(data.as_dict()) if data is not None else None
        if saved is not None:
            self._queue.volume = saved.volume

    @property
    def extra_restore_state_data(self) -> _SpeakerData:
        return _SpeakerData(self._queue.volume)

    async def async_will_remove_from_hass(self) -> None:
        if self._unlisten is not None:
            self._unlisten()
            self._unlisten = None
        self._queue.close()
        await super().async_will_remove_from_hass()

    async def async_set_volume_level(self, volume: float) -> None:
        """Keep the volume for the next sound; a playing one keeps its own."""

        self._queue.volume = max(0.01, min(1.0, volume))
        self.async_write_ha_state()

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any,
    ) -> None:
        """Play speech or another sound once the one before it is over."""

        await self._queue.async_play(media_id, entity_id=self.entity_id)

    async def async_media_stop(self) -> None:
        await self._queue.async_stop()

    async def async_browse_media(
        self, media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        return await media_source.async_browse_media(
            self.hass, media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """How the last sound ended, for automations that care about a cut-off."""

        return {"last_result": self._queue.last_result}
