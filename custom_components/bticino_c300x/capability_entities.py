"""Entities that exist only while the station's agent offers their function.

A platform creates each of these only on its capability. When an agent no
longer offers one (an agent update withdrew it, for example memos on a
Classe 100X), the entity it left in the registry is removed at the next
start, so none stays unprovided.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .capabilities import (
    answering_machine_message_delete_supported,
    answering_machine_messages_supported,
    capability_is_supported,
    maintenance_action_is_advertised,
    memo_delete_supported,
    memos_supported,
    voice_memos_supported,
)


def _offered(capability: str) -> Callable[[dict[str, Any]], bool]:
    return lambda capabilities: capability_is_supported(capabilities, capability)


# (platform, entity key, the check the platform creates the entity with).
CAPABILITY_ENTITIES: tuple[tuple[str, str, Callable[[dict[str, Any]], bool]], ...] = (
    ("sensor", "text_memos", memos_supported),
    ("sensor", "voice_memos", voice_memos_supported),
    ("button", "delete_latest_text_memo", memo_delete_supported),
    (
        "button", "delete_latest_voice_memo",
        lambda capabilities: memo_delete_supported(capabilities) and voice_memos_supported(capabilities),
    ),
    ("sensor", "voicemail_messages", answering_machine_messages_supported),
    ("button", "delete_latest_video_message", answering_machine_message_delete_supported),
    ("switch", "answering_machine", _offered("answering_machine")),
    ("sensor", "station_call_state", _offered("calls")),
    ("button", "reload_gui", lambda capabilities: maintenance_action_is_advertised(capabilities, "gui_reload")),
)


def withdrawn_capability_entity_keys(capabilities: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """The entities whose function the agent's reported capabilities no longer offer."""

    if not isinstance(capabilities, dict) or not capabilities:
        # Nothing reported (the agent did not answer): nothing is judged.
        return ()
    return tuple((platform, key) for platform, key, offered in CAPABILITY_ENTITIES if not offered(capabilities))
