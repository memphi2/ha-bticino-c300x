"""Classify individually addressed station records, never action capabilities."""

from __future__ import annotations

import re

from .station_inventory import Row

# Positive archive roles. A class is not an instance identifier: several
# classes describe groups, commands or general destinations even with a WHERE.
_CLASSES: dict[str, tuple[int, ...]] = {
    "actuator": (3008,),
    "amplifier": (11001, 11029),
    "automation": (3000, 3001, 3002, 3007, 3012, 3013),
    "auxiliary_source": (11033,),
    "circuit_breaker": (6101, 6102, 6103),
    "contact": (3004,),
    "dimmer": (2001,),
    "dimmer_100": (2002,),
    "energy_meter": (6105,),
    "external_intercom": (10053,),
    "hvac": (4303, 4305, 4307, 4309),
    "internal_intercom": (10052,),
    "light": (2003,),
    "load_control": (6111, 6112),
    "load_monitor": (6104,),
    "multimedia_source": (11034,),
    "power_amplifier": (11004, 11031),
    "radio_source": (11032,),
    "switchboard": (10054,),
    "temperature_probe": (8002, 8004, 8005, 8006, 8007, 8008, 8009, 8102),
    "thermostat": (8003,),
    "tvcc": (10061,),
    "vde_camera": (10051,),
}

# An omitted variant can also mean cid == class_id. Admit it for a mixed
# class only when that base class itself identifies an individual role.
_VARIANTS: dict[int, tuple[int | None, ...]] = {
    3000: (None, 3001),
    3002: (3008,),
    3004: (None, 3013),
    3007: (3000, 3001),
    3012: (3017, 3019),
    3013: (3017, 3019),
    6105: (None, 6106, 6107, 6108, 6109, 6110),
}
_BUS_ADDRESS = re.compile(r"[0-9]+(?:#[0-9]+)*")
_PLACE_PREFIXES = {
    "actuator": "2", "external_intercom": "1", "internal_intercom": "1",
    "switchboard": "3", "tvcc": "24", "vde_camera": "24",
}


def is_addressed_device(row: Row) -> bool:
    """Use only on complete archive snapshots; preserve the exact role and WHERE."""
    cid, vid, address = row.class_id, row.variant_id, row.address
    if (type(cid) is not int or cid not in _CLASSES.get(row.kind, ())
            or (vid is not None and type(vid) is not int)
            or vid not in _VARIANTS.get(cid, (None,))):
        return False
    if not isinstance(address, str) or not 0 < len(address) < 24 or not _BUS_ADDRESS.fullmatch(address):
        return False
    if prefixes := _PLACE_PREFIXES.get(row.kind):
        # A place has a separate one-digit device prefix and numeric WHERE.
        # Keep qualified routes intact. A camera on prefix 4 is not evidence
        # of the executable prefix-2 SIP route, even with the same number.
        return len(address) >= 2 and address[0] in prefixes and address[1] != "#"
    return True
