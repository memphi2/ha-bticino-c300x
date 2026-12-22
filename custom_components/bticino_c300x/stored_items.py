"""Shared spec for the two device-stored item families (video messages, memos).

The voicemail/answering-machine and manual-memo features expose the same
entity shapes (a metadata sensor plus a delete-latest button) over different
agent endpoints, dispatcher signals, and payload keys. This spec captures
everything family-specific so sensor.py and button.py can share one
implementation per entity shape instead of maintaining line-for-line twins.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .api import (
    normalize_answering_machine_messages,
    normalize_memos,
)
from .const import SIGNAL_MEMOS_CHANGED, SIGNAL_VIDEO_MESSAGES_CHANGED
from .message_refresh import (
    async_answering_machine_messages,
    async_memos,
    schedule_answering_machine_messages_refresh,
    schedule_memos_refresh,
)


@dataclass(frozen=True)
class StoredItemsSpec:
    """Everything family-specific about one stored-item collection."""

    payload_attr: str
    signal: str
    items_key: str
    normalize: Callable[[dict[str, Any]], dict[str, Any]]
    fetch: Callable[..., Awaitable[dict[str, Any]]]
    schedule_refresh: Callable[[Any, Any], None]
    delete_item: Callable[[Any, str], Awaitable[Any]]
    refresh_error: str
    unsupported_error: str
    delete_error: str


VIDEO_MESSAGE_ITEMS = StoredItemsSpec(
    payload_attr="answering_machine_messages",
    signal=SIGNAL_VIDEO_MESSAGES_CHANGED,
    items_key="messages",
    normalize=normalize_answering_machine_messages,
    fetch=async_answering_machine_messages,
    schedule_refresh=schedule_answering_machine_messages_refresh,
    delete_item=lambda api, item_id: api.async_delete_answering_machine_message(
        item_id
    ),
    refresh_error="C300X video-message refresh failed",
    unsupported_error=(
        "The installed C300X device agent does not support deleting video messages"
    ),
    delete_error="C300X video-message delete failed",
)

MEMO_ITEMS = StoredItemsSpec(
    payload_attr="memos",
    signal=SIGNAL_MEMOS_CHANGED,
    items_key="memos",
    normalize=normalize_memos,
    fetch=async_memos,
    schedule_refresh=schedule_memos_refresh,
    delete_item=lambda api, item_id: api.async_delete_memo(item_id),
    refresh_error="C300X memo refresh failed",
    unsupported_error=(
        "The installed C300X device agent does not support deleting memos"
    ),
    delete_error="C300X memo delete failed",
)
