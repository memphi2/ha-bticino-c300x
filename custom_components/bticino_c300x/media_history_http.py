"""Camera-authorized chronological HA snapshot/capture history, without device I/O."""

from __future__ import annotations

import re
import time
from typing import Any

from aiohttp import web

from .capture_history import CLOCK_TOLERANCE
from .config_snapshots import snapshot_options
from .const import DOMAIN
from .media_history import PUBLIC_FIELDS, inventory, read_item, video_records
from .media_history_scoped import (
    authorize_history,
    request_scope,
    scoped_inventory,
)
from .media_http import HomeAssistantView, media_response, media_window
from .media_owner import indexed_image_owners, scope_owner

_ID = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class C300XMediaHistoryView(HomeAssistantView):
    """No query: station camera grant. With a source: only that camera's grant."""

    url = f"/api/{DOMAIN}/media-history/{{entry_id}}"
    extra_urls = [f"/api/{DOMAIN}/media-history/{{entry_id}}/{{media_id}}"]
    name = f"api:{DOMAIN}:media_history"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str,
                  media_id: str | None = None) -> web.Response:
        scope = request_scope(getattr(request, "query", {}))

        entry, manager, camera = authorize_history(request, entry_id, scope)
        journal = manager.journal
        runtime = getattr(entry, "runtime_data", None)
        if media_id is not None and not _ID.fullmatch(media_id):
            raise web.HTTPNotFound()
        if manager.lock.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "2"})

        def recheck(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            current_entry, current_manager, current_camera = authorize_history(request, entry_id, scope)
            if (current_entry is not entry or current_manager is not manager
                    or current_camera != camera
                    or getattr(entry, "runtime_data", None) is not runtime
                    or manager.journal is not journal
                    or (journal is not None and journal.closed)):
                raise web.HTTPNotFound()
            now = time.time()
            days = snapshot_options(entry).retention_days
            index = manager.scoped_index
            proofs = index.scope_proofs(scope.key, scope.value) if scope else {}
            current_videos = {} if scope else {
                record["clip"]["name"]: record for record in video_records(journal)
            }
            kept = []
            for item in items:
                if (not now - days * 86400 < item["at"] <= now + CLOCK_TOLERANCE
                        or (item["kind"] == "image"
                            and not manager.shows(indexed_image_owners(entry, index, item["identity"]["name"])))
                        or (scope and item["record"] != proofs.get((item["kind"], item["identity"]["name"])))
                        or (not scope and item["kind"] == "video" and item["record"] !=
                            current_videos.get(item["identity"]["name"]))):
                    continue
                item["expires_at"] = item["at"] + days * 86400
                kept.append(item)
            return kept

        async with manager.lock:
            try:
                days = snapshot_options(entry).retention_days
                if scope is None:
                    items = await manager.disk_job(
                        inventory, manager.hass, entry_id, True, days, video_records(journal),
                    )
                else:
                    proofs = manager.scoped_index.scope_proofs(scope.key, scope.value)
                    items = []
                    if proofs:
                        items = await manager.disk_job(
                            scoped_inventory, manager.hass, entry_id, scope,
                            manager.saves(scope_owner(entry, scope.key, scope.value)), days, proofs, media_id,
                        )
                items = recheck(items)
                if media_id is None:
                    # A visit's image and recording carry what the AI Task said it shows.
                    # A recording also carries what was said in it.
                    described = journal.media_descriptions() if journal is not None else {}
                    heard = journal.media_transcripts() if journal is not None else {}
                    payload: dict[str, Any] = {"items": [
                        {key: item[key] for key in PUBLIC_FIELDS} | {
                            field: text for field, texts in (("description", described), ("transcript", heard))
                            if (text := texts.get(item["identity"]["name"]))
                        } for item in items
                    ]}
                    if scope is not None:
                        payload["scope"] = {scope.key: scope.value}
                    return web.json_response(payload, headers=_HEADERS)
                item = next((item for item in items if item["id"] == media_id), None)
                if item is None:
                    raise web.HTTPNotFound()
                size = item["identity"]["signature"][2] if item["kind"] == "video" else None
                content = await manager.disk_job(
                    read_item, manager.hass, entry_id, item, snapshot_options(entry).retention_days,
                    None if size is None else media_window(request, size),
                )
            except (OSError, ValueError) as err:
                raise web.HTTPNotFound() from err
            if not recheck([item]) or content is None:
                raise web.HTTPNotFound()
        response = (web.Response(body=content, content_type="image/jpeg")
                    if item["kind"] == "image" else media_response(request, content, "video/mp4", size=size))
        response.headers.update(_HEADERS)
        return response
