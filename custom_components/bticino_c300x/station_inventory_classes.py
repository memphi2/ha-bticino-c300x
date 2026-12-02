"""Public firmware classes in the native station inventory, unrelated to device IDs."""

from __future__ import annotations

from typing import Any

CLASSES: dict[str, tuple[int, ...]] = {
    "actuator": (3008,),
    "alarm_auxiliary": (13101,),
    "alarm_scenario": (13010,),
    "alarm_zone": (13000,),
    "amplifier": (11001, 11003, 11029, 11035),
    "amplifier_group": (11002, 11030),
    "automation": (3000, 3001, 3002, 3007, 3012, 3013),
    "automation_group": (3005, 3006, 3014),
    "auxiliary_source": (11033,),
    "circuit_breaker": (6101, 6102, 6103),
    "connected_lock": (10050,),
    "contact": (3004,),
    "dimmer": (2001,),
    "dimmer_100": (2002,),
    "energy_meter": (6105,),
    "external_intercom": (10053,),
    "gateway": (26001,),
    "general_intercom": (10052,),
    "hvac": (4302, 4303, 4305, 4307, 4309),
    "hvac_command": (8011, 8012, 8013, 8015, 8016, 8017),
    "hvac_scenario": (8010, 8014),
    "internal_intercom": (10052,),
    "ip_camera": (10051, 10053, 10054, 10061),
    "light": (2003,),
    "light_group": (2004,),
    "load_control": (6111, 6112),
    "load_monitor": (6104,),
    "lock": (10050,),
    "media_link": (16001, 16002, 16003, 16004, 16005),
    "multimedia_source": (11034, 16000, 16006, 16007, 16008),
    "outdoor_unit": (10050,),
    "pager": (10059,),
    "power_amplifier": (11004, 11031),
    "radio_source": (11032,),
    "scenario": (1001, 9001),
    "scenario_module": (1002,),
    "scheduled_scenario": (9002,),
    "stair_light": (2009,),
    "switchboard": (10054,),
    "temperature_probe": (8002, 8004, 8005, 8006, 8007, 8008, 8009, 8102),
    "thermostat": (8001, 8003, 8101),
    "tvcc": (10061,),
    "vde_camera": (10051,),
}
_VARIANTS: dict[int, tuple[int, ...]] = {
    2001: (2004,),
    2002: (2004,),
    2003: (2004,),
    3000: (3001, 3014, 3016),
    3002: (3008, 3015),
    3004: (3013,),
    3005: (3014, 3016),
    3007: (3000, 3001, 3014, 3016),
    3012: (3017, 3018, 3019, 3020),
    3013: (3017, 3018, 3019, 3020),
    3014: (3021, 3022),
    6105: (6106, 6107, 6108, 6109, 6110),
    10050: (10060,),
}
_CLASS_NAMES = {
    4303: "air_conditioner",
    4305: "air_handling_unit",
    4307: "underfloor_heating",
    4309: "variable_air_volume",
    6101: "stop_and_go",
    6102: "stop_and_go_plus",
    6103: "stop_and_go_btest",
}


def public_class(
    kind: str, class_id: Any, variant_id: Any
) -> tuple[int | None, int | None]:
    if type(class_id) is not int or class_id not in CLASSES.get(kind, ()):
        return None, None
    if type(variant_id) is not int or variant_id not in _VARIANTS.get(class_id, ()):
        return class_id, None
    return class_id, variant_id


def function_key(kind: str, class_id: int | None, variant_id: int | None) -> str:
    if class_id is None:
        return kind
    if class_id == 6105 and variant_id is not None:
        return {
            6106: "water_meter",
            6107: "gas_meter",
            6108: "hot_water_meter",
            6109: "heating_cooling_meter",
            6110: "custom_meter",
        }.get(variant_id, kind)
    if (class_id, variant_id) in ((3000, 3001), (3012, 3019)):
        return "up_down_automation"
    if (class_id, variant_id) == (3012, 3017):
        return "open_close_automation"
    return _CLASS_NAMES.get(class_id, kind)
