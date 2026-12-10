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
# A dialed address is an outdoor unit's or camera's where: digits and '#'
# (``21``, ``20#2``), which the code pattern above would refuse.
_DIAL_ADDRESS = re.compile(r"[0-9][0-9#]{0,22}")
START_KINDS = ("station", "fixed")

# The latest snapshot changes with each capture; history only fills the recorder.
DOORBELL_UNRECORDED_ATTRIBUTES = frozenset({"snapshot_latest", "snapshot_captured_at", "snapshot_description"})


def media_error(bridge: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Return the agent's last media error code and its UTC time, if safe.

    The agent keeps the code until a later start succeeds, so the time says
    whether it belongs to the attempt in question. Only diagnostics show it:
    they read the agent's video status at download time. The camera reads it
    only on its own status reads, which miss a PLAY that fails after the
    readiness probe, so a camera attribute could show nothing or an older code.
    """

    code = bridge.get("last_error")
    if not isinstance(code, str) or not _MEDIA_ERROR_CODE.fullmatch(code):
        return None, None
    at = bridge.get("last_error_at")
    return code, at if isinstance(at, str) and _MEDIA_ERROR_TIME.fullmatch(at) else None


def dial_address(value: Any) -> str | None:
    """Return an address the station dials for a view, if it has that form."""

    return value if isinstance(value, str) and _DIAL_ADDRESS.fullmatch(value) else None


def start_failures(bridge: Mapping[str, Any]) -> dict[str, dict[str, str | None] | None] | None:
    """Return why the last start of the station path and of a fixed path failed.

    The agent keeps each record until a start of the same kind succeeds;
    ``bridge.last_error`` is cleared by any session, also another path's.
    Each kind is None (no failed start) or its code, UTC time and dialed
    address, a field that has not the agent's form as None. None in all when
    the agent reports no record: nothing is known then, which is not "no
    failure".
    """

    records = bridge.get("last_start_failure")
    if not isinstance(records, Mapping):
        return None
    result: dict[str, dict[str, str | None] | None] = {}
    for kind in START_KINDS:
        record = records.get(kind)
        if not isinstance(record, Mapping):
            result[kind] = None
            continue
        code, at = record.get("code"), record.get("at")
        result[kind] = {
            "code": code if isinstance(code, str) and _MEDIA_ERROR_CODE.fullmatch(code) else None,
            "at": at if isinstance(at, str) and _MEDIA_ERROR_TIME.fullmatch(at) else None,
            "address": dial_address(record.get("address")),
        }
    return result


def doorbell_bridge_attributes(bridge: Mapping[str, Any]) -> dict[str, Any]:
    """Return the station camera attributes taken from the bridge status."""

    picture_supported = bridge.get("picture_controls_supported") is True
    shared_picture = bridge.get("picture_controls_scope") == "ring_and_on_demand"
    return {
        "picture_controls_supported": picture_supported,
        "picture_controls_scope": (
            ("ring_and_on_demand" if shared_picture else "ring") if picture_supported else None
        ),
    }
