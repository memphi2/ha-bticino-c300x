"""Which device's "Save images" switch an image belongs to.

The station, every outdoor unit and every TVCC/VDE camera on its own
accessory device have their own switch. A TVCC/VDE camera without an
accessory device sits on the station's device and follows its switch.
A station display image is taken by the station: it needs the station's
switch, and also the switch of the unit it was attributed to.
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


def station_image_owners(unit_id: str | None) -> tuple[str, ...]:
    """The switches a station display image needs: the station's, and its unit's."""

    return (STATION,) if unit_id is None else (STATION, unit_owner(unit_id))


def _owners(entry: Any, name: str, key: str, value: str) -> tuple[str, ...]:
    from .snapshot_store import _FILE_NAME

    match = _FILE_NAME.fullmatch(name)
    if key == "unit_id" and match is not None and not match["scoped"]:
        return station_image_owners(value)
    return (scope_owner(entry, key, value),)


def indexed_image_owners(entry: Any, index: Any, name: str) -> tuple[str, ...]:
    """The switches one image needs, from the index's cached associations."""

    scope = index.image_scope(name)
    return (STATION,) if scope is None else _owners(entry, name, *scope)


def image_owners(entry: Any, records: Iterable[Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """Image file name to the switches it needs, from the scoped index.

    An image without an association is a station display image of no unit:
    ``(STATION,)``.
    """

    owners: dict[str, tuple[str, ...]] = {}
    for record in records:
        identity = record.get("identity")
        name = identity.get("name") if isinstance(identity, Mapping) else None
        if record.get("kind") != "image" or not isinstance(name, str):
            continue
        key = "unit_id" if "unit_id" in record else "source_id"
        value = record.get(key)
        if isinstance(value, str):
            owners.setdefault(name, _owners(entry, name, key, value))
    return owners
