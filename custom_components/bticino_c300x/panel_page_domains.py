"""Domains shown on each Smart Home page; a leaf module without package imports."""

from homeassistant.const import Platform

from .panel_details import THERMOSTATS

PAGES = {
    "favorites": tuple(
        sorted(
            {p.value for p in Platform}
            | {
                "alert",
                "automation",
                "configurator",
                "plant",
                "remember_the_milk",
                "tag",
                "counter",
                "group",
                "input_boolean",
                "input_button",
                "input_datetime",
                "input_number",
                "input_select",
                "input_text",
                "person",
                "schedule",
                "script",
                "sun",
                "timer",
                # A platform since Home Assistant 2026.12.
                "timer_list",
                "zone",
                "proximity",
                "persistent_notification",
            }
        )
    ),
    "lights": ("light", "switch", "input_boolean"),
    "shades": ("cover",),
    "climate": THERMOSTATS,
}
PAGES["more"] = PAGES["favorites"]
PAGES["alarm"] = ("alarm_control_panel",)
PAGES["cameras"] = ("camera", "image")
# Names of the pages that are not lists of entities.
SPECIAL_PAGE_NAMES = ("energy", "visitors")
