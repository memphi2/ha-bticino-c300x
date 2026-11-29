"""Serve retained stills through an exact camera grant, not the generic HA proxy."""

from __future__ import annotations

from dataclasses import dataclass
from hmac import compare_digest

from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .camera_media.scoped_source import ScopedSourceCamera
from .const import DOMAIN
from .entry_types import BticinoC300XConfigEntry
from .media import HomeAssistantView, runtime_entry
from .media_history_scoped import Scope
from .scoped_camera_stills import async_scoped_camera_image
from .snapshots import get_snapshots


@dataclass(frozen=True)
class _Binding:
    entry: BticinoC300XConfigEntry
    camera: ScopedSourceCamera
    registry_id: str
    scope: Scope


def _authorize(request: web.Request, entry_id: str, entity_id: str) -> _Binding:
    hass = request.app["hass"]
    row = er.async_get(hass).async_get(entity_id)
    entry = runtime_entry(hass, entry_id)
    if (row is None or row.platform != DOMAIN or row.domain != "camera" or row.disabled_by is not None
            or row.config_entry_id != entry_id or entry is None or entry.state is not ConfigEntryState.LOADED):
        raise web.HTTPNotFound()
    try:
        camera = get_camera_from_entity_id(hass, entity_id)
    except HomeAssistantError:
        raise web.HTTPNotFound() from None
    if (not isinstance(camera, ScopedSourceCamera) or camera.entity_id != entity_id
            or camera.unique_id != row.unique_id or (scope := camera.retained_still_scope(entry)) is None):
        raise web.HTTPNotFound()
    user = request.get(KEY_HASS_USER)
    if user is None or not user.permissions.check_entity(entity_id, POLICY_READ):
        tokens = request.query.getall("token", ())
        if (len(tokens) != 1 or not 0 < len(tokens[0]) <= 64 or not tokens[0].isascii()
                or not any(compare_digest(tokens[0], token) for token in camera.access_tokens)):
            raise web.HTTPForbidden()
    return _Binding(entry, camera, row.id, scope)


class C300XCameraStillView(HomeAssistantView):
    """Support HA's tokenized entity pictures as well as authenticated readers."""

    url = f"/api/{DOMAIN}/camera-still/{{entry_id}}/{{entity_id}}"
    name = f"api:{DOMAIN}:camera_still"
    requires_auth = False

    async def get(self, request: web.Request, entry_id: str, entity_id: str) -> web.Response:
        binding = _authorize(request, entry_id, entity_id)
        hass = request.app["hass"]
        manager = get_snapshots(hass, entry_id)
        if manager is None or manager.entry is not binding.entry or manager.closed:
            raise web.HTTPNotFound()
        if manager.lock.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "2"})
        async with manager.lock:
            content = await async_scoped_camera_image(hass, binding.entry, binding.scope)
        current = _authorize(request, entry_id, entity_id)
        if (content is None or current.entry is not binding.entry or current.camera is not binding.camera
                or current.registry_id != binding.registry_id or current.scope != binding.scope):
            raise web.HTTPNotFound()
        return web.Response(body=content, content_type="image/jpeg", headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        })
