"""Conservative call ownership for automatic ring-capture cleanup."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from homeassistant.core import callback

from ..const import EVENT_AGENT_EVENT_RECEIVED
from ..event_payload import agent_event_key, ring_media_closed


class RingCaptureCallGuard:
    """Reject cleanup after observed call transitions or ambiguous status.

    The capture hangs up the call it answered: still the ring that was
    answered then, by its media start, with no call event since. Who else
    watches does not count. A ring's previews stay attached through the
    answer and get no sound, and no card joins the call while the capture
    holds the doorbell's admission. A capture bound to a call hangs up
    through the agent's call-scoped action, which refuses another press; one
    without a binding hangs up the current call on this evidence alone.
    """

    def __init__(self, hass: Any, entry_id: str, call_id: str | None = None) -> None:
        self.call_id = call_id
        self.invalidated = False
        self.finished = False
        self.started_at: str | None = None
        task = asyncio.current_task()

        @callback
        def changed(event: Any) -> None:
            if event.data.get("entry_id") != entry_id:
                return
            kind = agent_event_key(event.data)
            if kind in {"doorbell_media_closed", "call_ended"} and not ring_media_closed(event.data, self.call_id):
                return
            if kind not in {
                "doorbell_pressed", "doorbell_media_closed", "call_ended",
                "home_call_started", "agent_restarted",
            }:
                return
            self.invalidated = True
            if self.finished:
                # The capture is done and published. The call changing now only
                # decides whether the cleanup may hang up; it must not turn the
                # finished capture into a cancelled one.
                return
            if task is not None and not task.done() and not task.cancelling():
                task.cancel()

        listen = getattr(getattr(hass, "bus", None), "async_listen", None)
        self._unsubscribe = listen(EVENT_AGENT_EVENT_RECEIVED, changed) if callable(listen) else None

    def observe_answered(self, status: Mapping[str, Any]) -> None:
        self.started_at = media_started_at(status)

    def matches(self, status: Mapping[str, Any]) -> bool:
        bridge = status.get("bridge")
        if not isinstance(bridge, Mapping):
            return False
        return bool(
            self._unsubscribe is not None
            and not self.invalidated
            and self.started_at is not None
            and media_started_at(status) == self.started_at
            and (status.get("media_owner") or bridge.get("media_owner")) == "ring"
            and (bridge.get("ring_answered") or bridge.get("ring_audio_active"))
            and not bridge.get("ring_hangup_requested")
            and not status.get("external_media_active")
            and not bridge.get("external_media_active")
        )

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None


def media_started_at(status: Mapping[str, Any]) -> str | None:
    bridge = status.get("bridge")
    value = bridge.get("last_media_started_at") if isinstance(bridge, Mapping) else None
    if value is None:
        value = status.get("last_media_started_at")
    return value if isinstance(value, str) and value.strip() else None
