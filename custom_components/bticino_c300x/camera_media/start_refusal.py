"""A camera start the agent refuses for a reason the user can read.

The agent's refusal becomes a translated error, so the stream's caller gets
the reason instead of an HTTP status. For a WebRTC offer the reason is also
the error's code: the card has a text for it in the user's language. The
WebRTC provider turns a failed stream source into its own error, so the
offer's context keeps the refusal and the error sent to the browser gets it.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from ..api_errors import VIEW_UNIT_RETRY_WAIT, C300XViewUnitRetryWaitError
from ..exceptions import home_assistant_error
from .ha_compat import WebRTCError
from .webrtc_session import webrtc_message_is_error

# The refusals the card names; frontend/c300x-translations.js has their texts.
CARD_REFUSALS = frozenset({VIEW_UNIT_RETRY_WAIT})


def start_refusal(err: BaseException) -> HomeAssistantError | None:
    """The translated error for an activation the agent refused, else None."""

    if isinstance(err, C300XViewUnitRetryWaitError):
        return home_assistant_error(VIEW_UNIT_RETRY_WAIT)
    return None


async def noting_refusal[T](context: Any, start: Awaitable[T]) -> T:
    """Run an offer's stream start; a refusal the card names is kept on its context."""

    try:
        return await start
    except HomeAssistantError as err:
        key = getattr(err, "translation_key", None)
        if key in CARD_REFUSALS:
            context.refusal = key
        raise


def refusal_message(message: Any, context: Any) -> Any:
    """A provider's error for a refused start, with the refusal as its code."""

    if context.refusal is None or not webrtc_message_is_error(message):
        return message
    return WebRTCError(context.refusal, str(getattr(message, "message", "") or context.refusal))
