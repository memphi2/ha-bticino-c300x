"""Where the station can be an Assist satellite, and what its diagnostics show.

No import of Home Assistant's Assist components: every platform asks here
whether to build its part, also on a station that has none.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .capabilities import capability_is_supported
from .entity import entry_entity_unique_id
from .entry_types import BticinoC300XConfigEntry

ASSIST_PLATFORM = "assist_satellite"
# Key of the satellite's unique id; the selects of Home Assistant's pipeline
# component append "-pipeline" and "-vad_sensitivity" to the same id.
ASSIST_KEY = "assist_satellite"
ASSIST_LISTEN_KEY = "assist_listen"
ASSIST_LISTENING_TONE_KEY = "assist_listening_tone"


def assist_satellite_supported(capabilities: Mapping[str, Any] | None) -> bool:
    """True where the agent can capture the microphone and play the answer.

    The only place that decides it, from what the agent advertises. The
    agent offers ``mic_capture`` on a Classe 300X with the sound tools, on
    firmware 1.7.19, 2.0.2 and 3.0.x; a Classe 100X advertises none and gets
    no Assist entity at all.
    """

    capabilities = capabilities or {}
    return capability_is_supported(capabilities, "mic_capture") and capability_is_supported(
        capabilities, "announcements",
    )


def entry_assist_satellite_supported(entry: BticinoC300XConfigEntry) -> bool:
    """`assist_satellite_supported` for a set-up entry."""

    return assist_satellite_supported(getattr(entry.runtime_data, "capabilities", None))


def assist_unique_id(entry: BticinoC300XConfigEntry) -> str:
    """Unique id of the satellite and prefix of its two selects' ids."""

    return entry_entity_unique_id(entry, ASSIST_KEY)


def assist_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """The microphone's state for a diagnostics download: never sound or text.

    ``last_status`` is what the agent said after the last time it listened.
    """

    if runtime is None:
        return None
    supported = assist_satellite_supported(getattr(runtime, "capabilities", None))
    satellite = getattr(runtime, "assist_satellite", None)
    status = getattr(satellite, "mic_status", None)
    return {
        "supported": supported,
        "satellite_loaded": satellite is not None,
        "satellite_state": str(satellite.state) if satellite is not None else None,
        "mic_open": bool(getattr(satellite, "mic_open", False)),
        "last_status": {
            "capturing": bool(status.get("capturing")),
            "busy": bool(status.get("busy")),
            "last_result": str(status.get("last_result") or "")[:40],
        } if isinstance(status, Mapping) else None,
    }
