"""Entry-scoped visitor list and existing media under the snapshot read policy."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_READ

from .config_snapshots import snapshot_options
from .const import DOMAIN
from .media_http import media_response, media_window
from .snapshot_http import C300XSnapshotView
from .snapshot_identity import read_snapshot, valid_snapshot
from .visitor_journal_media import read_clip, valid_clip

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _revision(identity: dict[str, Any] | None) -> str | None:
    if identity is None:
        return None
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class C300XVisitorJournalView(C300XSnapshotView):
    """Use exactly the existing camera/entry authorization decision."""

    url = f"/api/{DOMAIN}/visitor-journal/{{entry_id}}"
    extra_urls = [f"/api/{DOMAIN}/visitor-journal/{{entry_id}}/{{visit_id}}/{{kind}}"]
    name = f"api:{DOMAIN}:visitor_journal"

    async def get(self, request: web.Request, entry_id: str, visit_id: str | None = None,
                  kind: str | None = None) -> web.Response:
        _, manager, _ = self._authorize(request, entry_id, POLICY_READ)
        journal = manager.journal
        if journal is None or journal.closed:
            raise web.HTTPNotFound()
        # A device whose "Save images" switch is off shows none of its images.
        originals = journal.items()
        items = [item if item["snapshot"] is None or manager.image_shown(item["snapshot"]["name"])
                 else {**item, "snapshot": None} for item in originals]
        if visit_id is None:
            return web.json_response({"visits": [{
                "id": item["id"], "at": item["at"], "outcome": item["outcome"],
                "expires_at": item["at"] + snapshot_options(manager.entry).retention_days * 86400,
                "image": item["snapshot"] is not None, "video": item["clip"] is not None,
                "image_revision": _revision(valid_snapshot(item["snapshot"])),
                "video_revision": _revision(valid_clip(item["clip"])),
                "image_at": int(item["snapshot"]["name"].split("-")[1]) / 1000 if item["snapshot"] else None,
                "video_at": item["clip"]["signature"][3] / 1_000_000_000 if item["clip"] else None,
            } for item in items]}, headers=_HEADERS)
        item = next((item for item in items if item["id"] == visit_id), None)
        if item is None:
            raise web.HTTPNotFound()
        if kind not in {"image", "video"} or not item["snapshot" if kind == "image" else "clip"]:
            raise web.HTTPNotFound()
        size = item["clip"]["signature"][2] if kind == "video" else 0
        window = media_window(request, size) if kind == "video" else None
        # Bound concurrent local file reads using the existing entry disk lock.
        if manager.lock.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "2"})
        async with manager.lock:
            try:
                if kind == "image":
                    # The preview cache cannot establish that the linked file still exists unchanged.
                    content = await manager.disk_job(
                        read_snapshot, manager.hass, entry_id, item["snapshot"],
                        snapshot_options(manager.entry).retention_days,
                    )
                else:
                    content = await manager.disk_job(read_clip, manager.hass, item["clip"], window)
            except (OSError, ValueError):
                content = None
        # Permission/lifecycle/retention can change while the executor was running.
        self._authorize(request, entry_id, POLICY_READ)
        original = next(current for current in originals if current["id"] == visit_id)
        if (journal.closed or original not in journal.items() or content is None
                or (kind == "image" and not manager.image_shown(item["snapshot"]["name"]))):
            raise web.HTTPNotFound()
        response = (
            web.Response(body=content, content_type="image/jpeg") if kind == "image"
            else media_response(request, content, "video/mp4", size=size)
        )
        response.headers.update(_HEADERS)
        return response
