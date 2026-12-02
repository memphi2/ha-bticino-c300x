"""Repair for an outdoor unit that does not answer the station camera's view request.

The station asks the unit at the dialed address for its picture and declines
the start when no answer comes: no unit is at that address, or it is not
reachable or busy with another call. The agent keeps that start failure in
its video status until a start of the station path succeeds; the Repair
follows it on every status the station camera reads anyway.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .camera_media.bridge_attributes import start_failures
from .entry_types import BticinoC300XConfigEntry

# The agent's code of that failure; the dialed address follows the colon.
VIEW_UNIT_NO_ANSWER = "view_unit_no_answer"


@callback
def async_sync_view_unit_issue(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, bridge: Any,
) -> None:
    """Show the Repair while the station path's last start failed for an unanswered unit.

    A status without the agent's start record changes nothing: it tells
    neither a failure nor its end.
    """

    failures = start_failures(bridge) if isinstance(bridge, Mapping) else None
    if failures is None:
        return
    from .repair_issues import (
        VIEW_UNIT_NO_ANSWER_ISSUE,
        async_create_view_unit_no_answer_issue,
        async_delete_repair_issue,
    )

    failure = failures["station"] or {}
    address = failure.get("address")
    failed_at = dt_util.parse_datetime(failure.get("at") or "")
    if (
        (failure.get("code") or "").startswith(f"{VIEW_UNIT_NO_ANSWER}:")
        and address is not None
        and failed_at is not None
    ):
        async_create_view_unit_no_answer_issue(
            hass, entry, address=address,
            time=dt_util.as_local(failed_at).strftime("%Y-%m-%d %H:%M"),
        )
    else:
        async_delete_repair_issue(hass, entry.entry_id, VIEW_UNIT_NO_ANSWER_ISSUE)
