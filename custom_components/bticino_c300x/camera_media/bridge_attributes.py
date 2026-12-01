"""Station camera attributes read from the agent's bridge status."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

# The agent's media error is a fixed code, optionally with one fixed detail
# (``ondemand_sip_setup_failed:answer_486``). Anything else is dropped rather
# than shown: an unexpected value may be text that cannot be redacted.
_MEDIA_ERROR_CODE = re.compile(r"[a-z0-9_]{1,40}(?::[a-z0-9_]{1,31})?")
_MEDIA_ERROR_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

# The error changes with each failed start; history only fills the recorder.
DOORBELL_UNRECORDED_ATTRIBUTES = frozenset(
    {"snapshot_latest", "snapshot_captured_at", "last_media_error", "last_media_error_at"}
)


def media_error(bridge: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Return the agent's last media error code and its UTC time, if safe.

    The agent keeps the code until a later start succeeds, so the time says
    whether it belongs to the attempt in question.
    """

    code = bridge.get("last_error")
    if not isinstance(code, str) or not _MEDIA_ERROR_CODE.fullmatch(code):
        return None, None
    at = bridge.get("last_error_at")
    return code, at if isinstance(at, str) and _MEDIA_ERROR_TIME.fullmatch(at) else None


def doorbell_bridge_attributes(bridge: Mapping[str, Any]) -> dict[str, Any]:
    """Return the station camera attributes taken from the bridge status."""

    picture_supported = bridge.get("picture_controls_supported") is True
    shared_picture = bridge.get("picture_controls_scope") == "ring_and_on_demand"
    code, at = media_error(bridge)
    return {
        "picture_controls_supported": picture_supported,
        "picture_controls_scope": (
            ("ring_and_on_demand" if shared_picture else "ring") if picture_supported else None
        ),
        "last_media_error": code,
        "last_media_error_at": at,
    }
