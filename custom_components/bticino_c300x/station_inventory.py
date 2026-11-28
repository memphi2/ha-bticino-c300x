"""A read-only, current-station inventory. Never derive actions or device addresses."""

from __future__ import annotations

import asyncio
import re
import string
import unicodedata
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .api import (
    C300XAgentApi,
    C300XAgentApiAuthError,
    C300XAgentApiConnectionError,
    C300XAgentApiError,
)
from .station_inventory_classes import CLASSES, function_key, public_class
from .validation_patterns import DEVICE_ACTIVATION_ADDRESS_RE

KINDS = frozenset(CLASSES)
_SIP_URI = re.compile(r"\bsips?:", re.IGNORECASE)
_MAX_ROWS = 128
_INVENTORY_TIMEOUT = 4.0
_FALLBACK = {
    "unnamed": "No name reported",
    "no_address": "No bus address reported",
    "no_individual_address": "No individual bus address needed",
    "empty": "No configured records reported.",
    "not_seen": "No outdoor unit discovered on the bus yet.",
    "no_manual": "No manual functions configured.",
    "unavailable": "Full station inventory unavailable.",
    "observed_unavailable": "Bus discovery unavailable.",
    "partial": "Only part of the station inventory is shown.",
    "truncated": "Display limit reached. Additional station records are not shown.",
    "station_address": "reported by the station",
}


@dataclass(frozen=True, slots=True)
class Row:
    kind: str
    name: str
    address: str
    address_from_station: bool = False
    class_id: int | None = None
    variant_id: int | None = None


@dataclass(slots=True)
class StationInventory:
    configured: list[Row] = field(default_factory=list)
    observed: list[Row] = field(default_factory=list)
    status: str = "unavailable"
    observed_available: bool = False


def _row(kind: Any, name: Any, address: Any, *, manual: bool = False) -> Row | None:
    if not isinstance(kind, str) or (
        kind not in KINDS and not (manual and kind == "generic")
    ):
        return None
    if not isinstance(name, str) or not isinstance(address, str):
        return None
    # Never print a network address, credential-bearing URI, command or ID as a bus address.
    safe_address = address if DEVICE_ACTIVATION_ADDRESS_RE.fullmatch(address) else ""
    safe_name = "" if "://" in name or _SIP_URI.search(name) else name[:96]
    return Row(kind, safe_name, safe_address)


def archive_inventory(data: Any) -> StationInventory:
    result = StationInventory()
    if not (
        isinstance(data, dict)
        and data.get("ok") is True
        and data.get("archive") == "ok"
        and isinstance(data.get("truncated"), bool)
        and isinstance(data.get("items"), list)
    ):
        return result
    items = data["items"]
    if data["truncated"] or len(items) > _MAX_ROWS:
        result.status = "truncated"
    elif data.get("partial", False) is not False:
        result.status = "partial"
    else:
        result.status = "ok"
    for record in items[:_MAX_ROWS]:
        row = (
            _row(record.get("type"), record.get("name"), record.get("address"))
            if isinstance(record, dict)
            else None
        )
        if row is None:
            if result.status == "ok":
                result.status = "partial"
        else:
            class_id, variant_id = public_class(
                row.kind, record.get("class_id"), record.get("variant_id")
            )
            if result.status == "ok" and (
                ("class_id" in record and class_id is None)
                or ("variant_id" in record and variant_id is None)
            ):
                result.status = "partial"
            result.configured.append(
                replace(row, class_id=class_id, variant_id=variant_id)
            )
    return result


async def _optional[T](read: Awaitable[T]) -> T | None:
    try:
        return await read
    except C300XAgentApiAuthError:
        raise
    except C300XAgentApiConnectionError as err:
        if err.http_status is None:
            raise
    except C300XAgentApiError:
        pass
    return None


async def _resolve_stair_light(api: C300XAgentApi, result: StationInventory) -> None:
    # The singleton archive object has no address of its own. Only the
    # station's matching activation can supply its actual configured address.
    stairs = [i for i, row in enumerate(result.configured) if row.kind == "stair_light"]
    if len(stairs) != 1 or result.configured[stairs[0]].address:
        return
    actions = await _optional(api.async_activations())
    if actions is None:
        return
    addresses = [
        item.get("address")
        for item in actions["items"]
        if (item.get("source"), item.get("id"), item.get("type"))
        == ("station", "station_stair_light", "stair_light")
    ]
    if (
        len(addresses) == 1
        and isinstance(address := addresses[0], str)
        and DEVICE_ACTIVATION_ADDRESS_RE.fullmatch(address)
    ):
        result.configured[stairs[0]] = replace(
            result.configured[stairs[0]], address=address, address_from_station=True
        )


async def _collect(api: C300XAgentApi, result: StationInventory) -> None:
    archive = archive_inventory(await _optional(api.async_station_inventory()))
    result.status, result.configured = archive.status, archive.configured
    fallback = result.status == "unavailable"
    if (units := await _optional(api.async_outdoor_units())) is not None:
        result.observed_available = True
        # Only the wire's explicit source is evidence: the runtime normalizer
        # supplies defaults for missing source, action_where and lock_where.
        for item in units.raw["units"][:_MAX_ROWS]:
            if not isinstance(item, dict):
                continue
            row = _row("outdoor_unit", item.get("name", ""), item.get("where"))
            if not row or not row.address:
                continue
            if item.get("source") == "seen":
                result.observed.append(row)
            elif fallback and item.get("source") == "archive":
                result.configured.append(row)
    if result.status == "ok":
        await _resolve_stair_light(api, result)
    if fallback:
        # These endpoints can supply positive records, never completeness (in
        # particular, an empty camera response says nothing about intercoms).
        if (cameras := await _optional(api.async_video_sources())) is not None:
            for item in cameras["items"][:_MAX_ROWS]:
                if row := _row(item["type"], item["name"], item["where"]):
                    result.configured.append(row)
        if (actions := await _optional(api.async_activations())) is not None:
            for item in actions["items"][:_MAX_ROWS]:
                if item.get("source") == "station" and (
                    row := _row(item["type"], item["name"], item["address"] or "")
                ):
                    result.configured.append(row)


async def async_read_inventory(api: C300XAgentApi) -> StationInventory:
    result = StationInventory()
    try:
        async with asyncio.timeout(_INVENTORY_TIMEOUT):
            await _collect(api, result)
    except TimeoutError, C300XAgentApiAuthError, C300XAgentApiConnectionError:
        # Preserve completed sections; never retry a refused login or an
        # unreachable station across the rest of the optional endpoints.
        pass
    return result


def _name(value: str) -> str:
    # HA renders the description as Markdown. Encode punctuation, including
    # angle brackets, backticks, links and HTML entities, as literal text.
    value = " ".join(value.split())
    return "".join(
        f"&#{ord(c)};" if c in string.punctuation else c
        for c in value
        if not unicodedata.category(c).startswith("C")
    )


def inventory_placeholders(
    snapshot: StationInventory,
    manual: Sequence[Mapping[str, Any]],
    labels: Mapping[str, str],
) -> dict[str, str]:
    def label(key: str) -> str:
        return (
            labels.get(key) or _FALLBACK.get(key) or key.replace("_", " ").capitalize()
        )

    def address(row: Row) -> str:
        if row.kind in ("pager", "general_intercom"):
            return label("no_individual_address")
        if row.address_from_station:
            return f"{row.address} ({label('station_address')})"
        return row.address or label("no_address")

    def rows(items: Sequence[Row]) -> str:
        lines = [
            f"- {label(function_key(row.kind, row.class_id, row.variant_id))} · "
            f"{_name(row.name) or label('unnamed')} · {address(row)}"
            for row in items
        ]
        identities: dict[str, set[tuple[int, int | None]]] = {}
        for row, line in zip(items, lines, strict=True):
            if row.class_id is not None:
                identities.setdefault(line, set()).add((row.class_id, row.variant_id))
        # Identifiers are useful only when all human-readable fields coincide.
        for i, (row, line) in enumerate(zip(items, lines, strict=True)):
            peers = identities.get(line, set())
            if row.class_id is None or len(peers) < 2:
                continue
            parts = []
            if any(cid != row.class_id for cid, _ in peers):
                parts.append(f"{label('firmware_class')} {row.class_id}")
            if row.variant_id is not None and any(
                cid == row.class_id and vid != row.variant_id for cid, vid in peers
            ):
                parts.append(f"{label('firmware_variant')} {row.variant_id}")
            if parts:
                lines[i] += f" ({', '.join(parts)})"
        return "\n".join(lines)

    configured = rows(snapshot.configured)
    if snapshot.status != "ok":
        configured = "\n\n".join(filter(None, (label(snapshot.status), configured)))
    return {
        "station_records": configured or label("empty"),
        "observed_records": rows(snapshot.observed)
        or label("not_seen" if snapshot.observed_available else "observed_unavailable"),
        "manual_records": rows(
            [
                row
                for item in manual
                if (
                    row := _row(
                        item.get("type"),
                        item.get("name"),
                        item.get("address", ""),
                        manual=True,
                    )
                )
            ]
        )
        or label("no_manual"),
    }
