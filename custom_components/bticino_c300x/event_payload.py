"""Helpers for C300X agent event payloads."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ._api_calls import valid_press_seq
from .event_types import agent_event_key as agent_event_key

_INTERCOM_PHASES = frozenset({"ringing", "answered", "ended"})
_INTERCOM_DIRECTIONS = frozenset({"incoming", "outgoing"})
_INTERCOM_KINDS = frozenset({"internal", "external", "general", "pager"})
_INTERCOM_REASONS = frozenset({"end_frame", "station_idle", "timeout"})
# The where of an indoor unit: bus digits.
_INTERCOM_PEER = re.compile(r"[0-9]{1,23}")


def ring_press_seq(data: Mapping[str, Any]) -> int | None:
    """Use the sequence carried by the native event, not a later call snapshot."""
    payload = data.get("data")
    return valid_press_seq(payload.get("press_seq")) if isinstance(payload, Mapping) else None


def ring_media_closed(data: Mapping[str, Any], call_id: Any) -> bool:
    """A doorbell_media_closed event ends the media of the ring with this call_id.

    The agent says whose media closed: ``data.kind`` is ``ring`` or ``view``,
    ``call_id`` the live call it belongs to. A view's close, or one of
    another call where both calls are known, leaves the ring's media open.
    """

    payload = data.get("data")
    if isinstance(payload, Mapping) and payload.get("kind") == "view":
        return False
    closed = data.get("call_id")
    return closed is None or call_id is None or closed == call_id


def intercom_call_event(data: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The event type and attributes of an ``intercom_call`` bus event, None when malformed.

    The agent's ``data``: ``phase`` (ringing, answered, ended), ``direction``,
    ``kind``, ``peer``, ``answered``, ``update`` and, once ended, ``reason``.
    A new phase fires ``incoming`` or ``outgoing`` (ringing), ``answered`` or
    ``ended``; an update of the same phase, which only fills in the peer or
    the kind, fires ``peer_identified``.
    """

    payload = data.get("data")
    if not isinstance(payload, Mapping):
        return None
    phase = payload.get("phase")
    direction = payload.get("direction")
    if phase not in _INTERCOM_PHASES or direction not in _INTERCOM_DIRECTIONS:
        return None
    kind = payload.get("kind")
    peer = payload.get("peer")
    reason = payload.get("reason")
    attributes = {
        "direction": direction,
        "kind": kind if kind in _INTERCOM_KINDS else None,
        "peer": peer if isinstance(peer, str) and _INTERCOM_PEER.fullmatch(peer) else None,
        "phase": phase,
        "answered": payload.get("answered") is True,
        "reason": reason if phase == "ended" and reason in _INTERCOM_REASONS else None,
    }
    if payload.get("update") is True and phase != "ended":
        return "peer_identified", attributes
    return (direction if phase == "ringing" else phase), attributes
