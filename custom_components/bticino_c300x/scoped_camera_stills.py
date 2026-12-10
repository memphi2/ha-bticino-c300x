"""A camera's poster: the newest retained, acquisition-proven image of its scope.

An outdoor unit's camera shows its own stills and the station display images
attributed to that unit, the newest by capture time first. It never shows an
unattributed display image or one of another unit; a TVCC or named camera
source shows only its own stills.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from .config_snapshots import snapshot_options
from .media_history_scoped import Scope
from .media_owner import indexed_image_owners
from .snapshot_identity import read_snapshot
from .snapshots import StreamSnapshots, get_snapshots

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .entry_types import BticinoC300XConfigEntry

_MAX_READS = 4


def _candidates(manager: StreamSnapshots, scope: Scope, days: int) -> list[dict[str, Any]]:
    cutoff = time.time() - days * 86400
    index = manager.scoped_index
    rows: list[dict[str, Any]] = []
    for row in index.scope_images(scope.key, scope.value):
        if row["at"] <= cutoff or len(rows) == _MAX_READS:
            break
        # The one gate of this module: every switch the image needs, its
        # scope's included (a station display image of a unit also needs the
        # station's).
        if manager.shows(indexed_image_owners(manager.entry, index, row["identity"]["name"])):
            rows.append(row)
    return rows


def _read_latest(hass: HomeAssistant, entry_id: str, candidates: list[dict[str, Any]],
                 days: int) -> tuple[dict[str, Any], bytes] | None:
    for row in candidates:
        try:
            if (content := read_snapshot(hass, entry_id, row["identity"], days)) is not None:
                return row, content
        except (OSError, ValueError):
            continue
    return None


def scoped_camera_image_metadata(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, scope: Scope,
) -> dict[str, Any]:
    """Publish a source-specific preview generation, not an authorization grant."""
    manager = get_snapshots(hass, entry.entry_id)
    if manager is None or manager.entry is not entry:
        return {}
    days = snapshot_options(entry).retention_days
    if not (images := _candidates(manager, scope, days)):
        return {}
    image = images[0]
    return {"stream_snapshots": True, "snapshot_latest": image["identity"]["name"],
            "snapshot_captured_at": image["at"], "snapshot_retention_days": days,
            "snapshot_description": manager.description(image["identity"]["name"])}


async def async_scoped_camera_image(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, scope: Scope,
) -> bytes | None:
    """Return a retained image without opening a stream or contacting the station."""
    manager = get_snapshots(hass, entry.entry_id)
    if (manager is None or manager.entry is not entry
            or not _candidates(manager, scope, snapshot_options(entry).retention_days)):
        # Nothing to show: no wait for the lock, which a switch turn may hold.
        return None
    async with manager.lock:
        days = snapshot_options(entry).retention_days
        if manager.closed or not (candidates := _candidates(manager, scope, days)):
            return None
        answer: tuple[dict[str, Any], bytes] | None = await manager.disk_job(
            _read_latest, hass, entry.entry_id, candidates, days,
        )
    if (answer is None or get_snapshots(hass, entry.entry_id) is not manager
            or answer[0] not in _candidates(manager, scope, snapshot_options(entry).retention_days)):
        return None
    return answer[1]
