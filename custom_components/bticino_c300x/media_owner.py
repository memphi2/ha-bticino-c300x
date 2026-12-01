"""Which device's "Save images" switch an image belongs to.

The station, every outdoor unit and every TVCC/VDE camera on its own
accessory device have their own switch. A TVCC/VDE camera without an
accessory device sits on the station's device and follows its switch.
A station image follows the unit it was attributed to, else the station.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

STATION = "station"
_CAMERA_KINDS = ("vde_camera", "tvcc")


def unit_owner(unit_id: str) -> str:
    return f"unit:{unit_id}"


def accessory_owner(source_id: str) -> str:
    return f"source:{source_id}"


def source_device(source_id: str) -> tuple[str, str] | None:
    """The accessory kind and bus address of a TVCC/VDE source id."""

    for kind in _CAMERA_KINDS:
        if source_id.startswith(f"{kind}_"):
            suffix = source_id.removeprefix(f"{kind}_")
            return (kind, suffix.replace("_", "#")) if suffix else None
    return None


def source_has_device(entry: Any, source_id: str) -> bool:
    """True when the source's camera sits on its own accessory device."""

    from .identity import station_id_known, station_unique_id
    from .inventory_devices import registered_device_info

    device = source_device(source_id)
    if device is None or getattr(entry, "runtime_data", None) is None or not station_id_known(entry):
        return False
    return registered_device_info(
        entry, *device, unique_id=station_unique_id(entry, f"camera_{source_id}"),
    ) is not None


def source_owner(entry: Any, source_id: str) -> str:
    return accessory_owner(source_id) if source_has_device(entry, source_id) else STATION


def scope_owner(entry: Any, key: str, value: str) -> str:
    """The owner of a unit_id or source_id scope (or of a MediaOrigin field)."""

    return unit_owner(value) if key == "unit_id" else source_owner(entry, value)


def image_owners(entry: Any, records: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Image file name to owner, from the scoped index; other images are the station's."""

    owners: dict[str, str] = {}
    for record in records:
        identity = record.get("identity")
        name = identity.get("name") if isinstance(identity, Mapping) else None
        if record.get("kind") != "image" or not isinstance(name, str):
            continue
        key = "unit_id" if "unit_id" in record else "source_id"
        value = record.get(key)
        if isinstance(value, str):
            owners.setdefault(name, scope_owner(entry, key, value))
    return owners
