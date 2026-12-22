"""Whether the owner of a fixed camera source still runs.

A leaf module: the card's target list and the camera entities ask it
without importing the camera's media code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntryState

if TYPE_CHECKING:
    from ..data import BticinoC300XRuntimeData
    from ..entry_types import BticinoC300XConfigEntry


def source_runtime_online(entry: BticinoC300XConfigEntry, runtime: BticinoC300XRuntimeData) -> bool:
    """Reject a disconnected, unloading or replaced owner of a fixed source."""
    return (
        getattr(entry, "runtime_data", None) is runtime
        and getattr(entry, "state", None) in (None, ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.LOADED)
        and runtime.connection_state.available
    )
