"""Opt-in display of recent visits. No camera acquisition or additional storage."""

from __future__ import annotations

import hmac
import json
from typing import Any

from aiohttp import web
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .capabilities import entry_device_ui_enabled
from .config_snapshots import snapshot_options
from .const import CONF_DASHBOARD_VISITORS, CONF_SHARED_SECRET, DOMAIN, MISSED_ONLY
from .dashboard_images import IMAGE_TILE_MAX_HEIGHT, IMAGE_TILE_WIDTH, scaled_jpeg
from .entry_config import entry_config_value
from .ha_dashboard_page import configured_ha_dashboard_page
from .identity import station_id_known, unit_device_identifier
from .media_http import HomeAssistantView, runtime_entry
from .snapshot_identity import read_snapshot
from .snapshots import get_snapshots

_LABELS = {
    "de": ("Besucher", "Angenommen", "Verpasst", "Besuch", "Außenstelle"),
    "en": ("Visitors", "Answered", "Missed", "Visit", "Outdoor unit"),
    "fr": ("Visiteurs", "Accepté", "Manqué", "Visite", "Poste extérieur"),
    "it": ("Visitatori", "Risposta", "Persa", "Visita", "Posto esterno"),
    "es": ("Visitantes", "Atendida", "Perdida", "Visita", "Placa exterior"),
}
_LIMIT = 12


def visitors_enabled(entry: Any) -> bool:
    return entry_config_value(entry, CONF_DASHBOARD_VISITORS) is True and (
        entry_device_ui_enabled(entry) and configured_ha_dashboard_page(entry) is None
    )


def _recent(manager: Any) -> list[dict[str, Any]]:
    if manager is None or manager.closed or not manager.journal or manager.journal.closed:
        return []
    rows: list[dict[str, Any]] = manager.journal.items(limit=_LIMIT)
    if entry_config_value(manager.entry, MISSED_ONLY) is True:
        return [row for row in rows if row.get("outcome") == "missed"]
    return rows


def _signature(entry: Any, item: dict[str, Any], manager: Any) -> str:
    secret = entry.data.get(CONF_SHARED_SECRET)
    image = item["snapshot"]
    if not secret or not image or not manager.image_shown(image["name"]):
        return ""
    payload = json.dumps(["display-visit", entry.entry_id, item["id"], image], sort_keys=True)
    return hmac.digest(secret.encode(), payload.encode(), "sha256").hex()[:32]


def _entrance_name(hass: Any, entry: Any, unit: str, fallback: str) -> str:
    if station_id_known(entry):
        device = dr.async_get(hass).async_get_device(identifiers={unit_device_identifier(entry, unit)})
        if device is not None and entry.entry_id in device.config_entries and (name := device.name_by_user or device.name):
            return str(name)
    return f"{fallback} {unit}"


def visitor_page(hass: Any, entry: Any, language: str) -> dict[str, Any] | None:
    if not visitors_enabled(entry):
        return None
    title, answered, missed, visit, outdoor = _LABELS.get(language, _LABELS["en"])
    stamped = snapshot_options(entry).timestamp
    manager = get_snapshots(hass, entry.entry_id)
    base = getattr(getattr(entry, "runtime_data", None), "display_image_base_url", "")
    rows = []
    names: dict[str, str] = {}
    for item in _recent(manager):
        when = dt_util.as_local(dt_util.utc_from_timestamp(item["at"]))
        unit = item.get("unit")
        if unit and unit not in names:
            names[unit] = _entrance_name(hass, entry, unit, outdoor)
        outcome = {"answered": answered, "missed": missed}.get(item["outcome"])
        label = " · ".join(filter(None, (outcome, names.get(unit or "")))) or visit
        source = ""
        if base and (sig := _signature(entry, item, manager)):
            source = f"{base}/api/{DOMAIN}/display_visit/{entry.entry_id}/{item['id']}?sig={sig}"
        rows.append({"label": label, "source": source, "outcome": item["outcome"],
                     "date": when.strftime("%d.%m.%Y %H:%M"), "stamped": stamped})
    return {"title": title, "visitors": {"rows": rows}} if rows else None


def _picture(hass: Any, entry_id: str, item: dict[str, Any], days: int) -> bytes | None:
    body = read_snapshot(hass, entry_id, item["snapshot"], days)
    return scaled_jpeg(body, IMAGE_TILE_WIDTH, IMAGE_TILE_MAX_HEIGHT) if body else None


class DisplayVisitorImage(HomeAssistantView):
    """Serve only a signed image still present on the enabled monitor page."""

    url = f"/api/{DOMAIN}/display_visit/{{entry_id}}/{{visit_id}}"
    name = f"api:{DOMAIN}:display_visit"
    requires_auth = False

    async def get(self, request: web.Request, entry_id: str, visit_id: str) -> web.Response:
        hass = request.app["hass"]
        entry = runtime_entry(hass, entry_id)
        manager = get_snapshots(hass, entry_id)
        if entry is None or manager is None or manager.entry is not entry:
            raise web.HTTPNotFound()
        supplied = request.query.get("sig", "").encode()

        def current() -> dict[str, Any]:
            if (runtime_entry(hass, entry_id) is not entry or entry.state is not ConfigEntryState.LOADED
                    or get_snapshots(hass, entry_id) is not manager or not visitors_enabled(entry)):
                raise web.HTTPNotFound()
            for item in _recent(manager):
                if item["id"] == visit_id:
                    expected = _signature(entry, item, manager)
                    if expected and hmac.compare_digest(expected.encode(), supplied):
                        return item
            raise web.HTTPNotFound()

        current()
        async with manager.lock:
            item = current()
            try:
                content = await manager.disk_job(
                    _picture, hass, entry_id, item, snapshot_options(entry).retention_days,
                )
            except (OSError, ValueError):
                content = None
        current()
        if not content:
            raise web.HTTPNotFound()
        return web.Response(body=content, content_type="image/jpeg", headers={"Cache-Control": "no-store"})
