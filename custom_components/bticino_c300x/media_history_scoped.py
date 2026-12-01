"""Project only immutable, acquisition-proven records for one camera."""

from __future__ import annotations

import re
import stat
import time
from collections.abc import Mapping
from typing import Any, NamedTuple

from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from .capture_history import CLOCK_TOLERANCE
from .const import DOMAIN
from .identity import (
    media_camera_unique_id,
    station_id_known,
    station_unique_id,
    unit_unique_id,
)
from .media import runtime_entry
from .media_history import _item
from .scoped_media_index import MAX_SCOPED_RECORDS
from .snapshot_identity import _signature, valid_snapshot
from .snapshot_store import _FILE_NAME, SnapshotStore
from .snapshots import get_snapshots
from .visitor_journal_media import _path, describe_clip, valid_clip

_ADDRESS = re.compile(r"[0-9]+(?:_[0-9]+)*")
_MAX_PROOFS = MAX_SCOPED_RECORDS


class Scope(NamedTuple):
    key: str
    value: str


def _valid_scope(key: str, value: Any) -> bool:
    if not isinstance(value, str):
        return False
    if key == "source_id":
        if value.startswith("tvcc_"):
            value = value.removeprefix("tvcc_")
        elif value.startswith("vde_camera_"):
            value = value.removeprefix("vde_camera_")
        else:
            return False
    elif key != "unit_id":
        return False
    return len(value) <= 23 and _ADDRESS.fullmatch(value) is not None


def request_scope(query: Mapping[str, str]) -> Scope | None:
    if not query:
        return None
    # MultiDict length counts repeated parameters, including identical ones.
    if len(query) != 1:
        raise web.HTTPBadRequest()
    key, value = next(iter(query.items()))
    if not _valid_scope(key, value):
        raise web.HTTPBadRequest()
    return Scope(key, value)


def authorize_history(request: web.Request, entry_id: str, scope: Scope | None) -> tuple[Any, Any, str]:
    hass = request.app["hass"]
    entry = runtime_entry(hass, entry_id)
    manager = get_snapshots(hass, entry_id)
    if (entry is None or entry.state is not ConfigEntryState.LOADED or not station_id_known(entry)
            or manager is None or manager.entry is not entry or manager.closed):
        raise web.HTTPNotFound()
    if scope is None:
        uid = media_camera_unique_id(entry)
    elif scope.key == "unit_id":
        uid = unit_unique_id(entry, scope.value, "camera")
    else:
        uid = station_unique_id(entry, f"camera_{scope.value}")
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("camera", DOMAIN, uid) if uid else None
    camera = registry.async_get(entity_id) if entity_id else None
    user = request.get("hass_user")
    if (camera is None or camera.config_entry_id != entry_id or camera.disabled_by is not None
            or user is None or not (user.is_admin or user.permissions.check_entity(entity_id, POLICY_READ))):
        raise web.HTTPForbidden()
    return entry, manager, camera.id


type Proofs = dict[tuple[str, str], dict[str, Any]]


def _display_image(name: str) -> bool:
    match = _FILE_NAME.fullmatch(name)
    return match is None or not match["scoped"]


def scoped_proofs(raw: Any, scope: Scope) -> Proofs:
    """Detach identities on the event loop and reject contradictory file ownership."""
    return proofs_by_scope(raw).get((scope.key, scope.value), {})


def proofs_by_scope(raw: Any) -> dict[tuple[str, str], Proofs]:
    """Every scope's proofs from one pass over the index (see scoped_proofs)."""
    if not isinstance(raw, list) or len(raw) > _MAX_PROOFS:
        return {}
    checked: Proofs = {}
    disputed: set[tuple[str, str]] = set()
    for row in raw:
        if not isinstance(row, dict) or (kind := row.get("kind")) not in ("image", "video"):
            continue
        identity = (valid_snapshot if kind == "image" else valid_clip)(row.get("identity"))
        if identity is None:
            continue
        key = (kind, identity["name"])
        owners = [field for field in ("unit_id", "source_id") if field in row]
        at = row.get("at")
        if (len(owners) != 1 or not _valid_scope(owners[0], row[owners[0]])
                or (type(at) is not int and type(at) is not float) or not 0 < at <= time.time() + CLOCK_TOLERANCE
                or (kind == "video" and "changed_ns" not in identity)
                or (kind == "image" and owners[0] == "source_id" and _display_image(identity["name"]))):
            # A station display image belongs to the station or a unit, never to a camera source.
            disputed.add(key)
            continue
        identity["signature"] = list(identity["signature"])
        proof = {"kind": kind, owners[0]: row[owners[0]], "at": at, "identity": identity}
        if checked.setdefault(key, proof) != proof:
            disputed.add(key)
    scopes: dict[tuple[str, str], Proofs] = {}
    for key, proof in checked.items():
        if key not in disputed:
            field = "unit_id" if "unit_id" in proof else "source_id"
            scopes.setdefault((field, proof[field]), {})[key] = proof
    return scopes


def scoped_inventory(hass: Any, entry_id: str, scope: Scope, enabled: bool, days: int,
                     proofs: Proofs, media_id: str | None) -> list[dict[str, Any]]:
    """Stat only this scope's proven candidates; neither scan directories nor read content."""
    now = time.time()
    cutoff = now - days * 86400
    store = SnapshotStore(hass, entry_id)
    items = []
    for (kind, name), proof in proofs.items():
        at, identity = proof["at"], proof["identity"]
        if not cutoff < at <= now + CLOCK_TOLERANCE:
            continue
        item = _item(f"{entry_id}:{scope.key}:{scope.value}", kind, at, identity, days)
        if media_id is not None and item["id"] != media_id:
            continue
        try:
            if kind == "image":
                match = _FILE_NAME.fullmatch(name)
                if not enabled or match is None or int(match[1]) / 1000 <= cutoff or not store._check_root():
                    continue
                info = (store.root / name).stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or _signature(info) != identity["signature"]:
                    continue
            elif describe_clip(hass, {"output_path": _path(hass, name)}) != identity:
                continue
        except (OSError, ValueError):
            continue
        item["record"] = proof
        items.append(item)
    return sorted(items, key=lambda item: (item["at"], item["id"]), reverse=True)
