"""Station-scoped dashboard offers from HA's registered, usable entities."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from string import punctuation
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .camera_media.ha_compat import CameraEntityFeature
from .camera_media.rtsp_url import station_source_url
from .camera_media.source_runtime import source_runtime_online
from .card_equipment import equipment_card_targets
from .card_inventory import additional_units
from .const import DOMAIN
from .identity import (
    accessory_identifier,
    station_device_identifier,
    station_id_known,
    station_unique_id,
)

CARD_TYPE = "custom:c300x-doorbell-call-card"
_SOURCE = re.compile(r"(tvcc|vde_camera)_([0-9]+(?:_[0-9]+)*)")


@dataclass(frozen=True, slots=True)
class ExtraCard:
    key: str
    card: dict[str, Any]
    label: str
    playable: bool = False
    diagnostic: str | None = None
    replaces: dict[str, Any] | None = None
    device_id: str | None = None
    former_camera: str | None = None


@dataclass(frozen=True, slots=True)
class CardOffer:
    units: tuple[str, ...]
    extras: tuple[ExtraCard, ...]

    @property
    def keys(self) -> tuple[str, ...]:
        return (
            *self.units,
            *(x.key for x in self.extras),
            *(
                f"live:{x.key}"
                for x in self.extras
                if x.playable and x.diagnostic is None
            ),
        )

    def placeholders(self) -> dict[str, str]:
        def label(value: str) -> str:
            return "".join(
                f"&#{ord(c)};" if c in punctuation else c
                for c in " ".join(value.split())[:128]
            )

        return {
            "additional_units": str(len(self.units)),
            "named_cameras": str(sum(x.playable for x in self.extras)),
            "equipment_count": str(sum(not x.playable for x in self.extras)),
            "target_names": ", ".join(label(x.label) for x in self.extras),
        }


def _named_cards(hass: HomeAssistant, entry: Any) -> dict[str, ExtraCard]:
    runtime = entry.runtime_data
    if (
        not isinstance(getattr(runtime, "capabilities", None), dict)
        or runtime.capabilities.get("unit_stream") is not True
        or not getattr(runtime, "connection_state", None)
        or not source_runtime_online(entry, runtime)
    ):
        return {}
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    station = devices.async_get_device_by_identifier(
        station_device_identifier(entry), entry.entry_id
    )
    if not station or station.disabled_by:
        return {}
    result = {}
    for row in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            row.domain != "camera"
            or row.platform != DOMAIN
            or row.disabled_by
            or row.hidden_by
        ):
            continue
        state = hass.states.get(row.entity_id)
        if (
            state is None
            or state.state in ("unknown", "unavailable")
            or state.attributes.get("restored")
        ):
            continue
        source = state.attributes.get("source_id")
        flags = state.attributes.get("supported_features")
        if (
            not isinstance(source, str)
            or not (match := _SOURCE.fullmatch(source))
            or state.attributes.get("source_type") != match[1]
            or len(match[2]) > 23
            or not isinstance(flags, int)
            or isinstance(flags, bool)
            or not flags & CameraEntityFeature.STREAM
            or row.unique_id != station_unique_id(entry, f"camera_{source}")
            or not station_source_url(entry, f"/cameras/{source}/video")
        ):
            continue
        kind, address = match[1], match[2].replace("_", "#")
        key = f"equipment:{kind}:{address}"
        # A generated diagnostic camera card can adopt live video only on its
        # own device. Preserve that card rather than adding a duplicate player.
        diagnostic = None
        device = devices.async_get_device_by_identifier(
            accessory_identifier(entry, kind, address), entry.entry_id
        )
        if row.device_id != station.id:
            if (
                not device
                or device.disabled_by
                or device.via_device_id != station.id
                or device.id != row.device_id
            ):
                continue
            sensor = registry.async_get_entity_id(
                "sensor",
                DOMAIN,
                station_unique_id(entry, f"accessory_{kind}_{address}_bus_address"),
            )
            member = registry.async_get(sensor) if sensor else None
            live = hass.states.get(sensor) if sensor else None
            if (
                member
                and member.config_entry_id == entry.entry_id
                and member.device_id == device.id
                and not member.disabled_by
                and not member.hidden_by
                and live
                and live.state == address
                and not live.attributes.get("restored")
            ):
                diagnostic = sensor
        result[key] = ExtraCard(
            key,
            {
                "type": CARD_TYPE,
                "card_type": "camera",
                "entity": row.entity_id,
                "entry_id": entry.entry_id,
            },
            f"{state.name} ({address})",
            True,
            diagnostic,
            device_id=row.device_id,
        )
    return result


def card_offer(hass: HomeAssistant, entry: Any) -> CardOffer:
    units = additional_units(entry)
    if (
        not getattr(entry, "runtime_data", None)
        or not station_id_known(entry)
        or er.DATA_REGISTRY not in getattr(hass, "data", {})
    ):
        return CardOffer(units, ())
    cards = {}
    registry = er.async_get(hass)
    for key, card in equipment_card_targets(hass, entry).items():
        anchor = (
            registry.async_get(card["entity"])
            if isinstance(card.get("entity"), str)
            else None
        )
        name = card.get("name") or card.get("title") or card["type"]
        _, kind, address = key.split(":", 2)
        previous = None
        replacement = None
        if anchor and card.get("card_type") == "camera":
            source = f"{kind}_{address.replace('#', '_')}"
            uid = station_unique_id(entry, f"camera_{source}")
            entity_id = registry.async_get_entity_id("camera", DOMAIN, uid)
            row = registry.async_get(entity_id) if entity_id else None
            if (
                row
                and row.config_entry_id == entry.entry_id
                and row.device_id == anchor.device_id
            ):
                status = hass.states.get(anchor.entity_id)
                camera = hass.states.get(row.entity_id)
                if (
                    not row.disabled_by
                    and not row.hidden_by
                    and status
                    and status.state == address
                    and not status.attributes.get("restored")
                    and camera
                    and camera.attributes.get("source_id", source) == source
                    and camera.attributes.get("source_type", kind) == kind
                ):
                    previous = row.entity_id
                else:
                    replacement = {
                        "type": CARD_TYPE,
                        "card_type": "camera",
                        "entity": row.entity_id,
                        "entry_id": entry.entry_id,
                    }
        cards[key] = ExtraCard(
            key,
            card,
            f"{name} ({address})",
            device_id=anchor.device_id if anchor else None,
            former_camera=previous,
            replaces=replacement,
        )
    for key, named in _named_cards(hass, entry).items():
        if not named.diagnostic and (equipment := cards.get(key)):
            named = replace(named, replaces=equipment.card)
        cards[key] = named
    return CardOffer(units, tuple(cards[key] for key in sorted(cards)))


@callback
def schedule_card_offer_sync(hass: HomeAssistant, entry: Any) -> None:
    """Coalesce additions until HA has written their first states."""
    active = (ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.LOADED)
    if getattr(entry, "state", None) not in active:
        return
    runtime = entry.runtime_data
    if getattr(runtime, "card_offer_sync_pending", False):
        return
    runtime.card_offer_sync_pending = True

    @callback
    def sync() -> None:
        from .repair_issues import async_sync_frontend_card_setup_hint_issue

        runtime.card_offer_sync_pending = False
        if getattr(entry, "runtime_data", None) is runtime and entry.state in active:
            async_sync_frontend_card_setup_hint_issue(hass, entry)

    hass.loop.call_soon(sync)
