"""Doorbell video helpers for BTicino C300X."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DEFAULT_VIDEO_STREAM_PATH, DOMAIN
from .entry_types import BticinoC300XConfigEntry
from .identity import media_camera_unique_id

CAMERA_DOMAIN = "camera"


def doorbell_camera_unique_id(entry: BticinoC300XConfigEntry) -> str | None:
    """Return the stable unique ID used by the doorbell camera entity."""

    return media_camera_unique_id(entry)


def resolve_doorbell_camera_entity_id(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> str | None:
    """Resolve the current doorbell camera entity ID from the entity registry."""

    unique_id = doorbell_camera_unique_id(entry)
    registry = er.async_get(hass)
    if unique_id is None or registry is None or not hasattr(registry, "async_get_entity_id"):
        return None
    entity_id = registry.async_get_entity_id(CAMERA_DOMAIN, DOMAIN, unique_id)
    return entity_id if isinstance(entity_id, str) else None


def safe_stream_path(path: Any) -> str:
    """Return a stream path without exposing full RTSP URLs as attributes."""

    text = str(path or DEFAULT_VIDEO_STREAM_PATH)
    if text.startswith("rtsp://"):
        return DEFAULT_VIDEO_STREAM_PATH
    return text
