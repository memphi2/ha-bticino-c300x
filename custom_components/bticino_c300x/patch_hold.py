"""Whether the station runs without the integration's patches.

A leaf module: the Repairs, the Display setting and the diagnostics all ask
it, and the diagnostics in turn update the Repairs and the Display setting.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def patches_held(entry: Any) -> bool:
    """Whether the station runs without the integration's patches after failed starts."""

    diagnostics = getattr(
        getattr(getattr(entry, "runtime_data", None), "diagnostics", None), "agent_diagnostics", None
    )
    return isinstance(diagnostics, Mapping) and diagnostics.get("patches_held") is True
