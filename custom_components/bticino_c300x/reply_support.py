"""Whether Home Assistant can speak a sentence at a station: one decision.

A sentence leaves in the codec the station runs, so Home Assistant must be
able to encode that codec. Its PyAV decides that, and not every PyAV has a
Speex encoder: the answer is asked once per codec, off the event loop, and
kept. The action reply_to_call refuses with it and the station camera tells
the card, which shows its quick replies only where a reply can be spoken.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from .ring_talkback import talkback_encoder_available
from .talkback_session import known_talkback_codec

_ENCODABLE: dict[bool, bool] = {}


async def async_reply_encodable(codec_pcmu: bool) -> bool:
    """Whether this Home Assistant encodes PCMU (else Speex)."""

    if codec_pcmu not in _ENCODABLE:
        _ENCODABLE[codec_pcmu] = await asyncio.to_thread(talkback_encoder_available, codec_pcmu)
    return _ENCODABLE[codec_pcmu]


async def async_prepare_reply_support() -> None:
    """Ask for both codecs, so that reply_supported needs no waiting."""

    for codec_pcmu in (True, False):
        await async_reply_encodable(codec_pcmu)


def reply_supported(entry: Any, bridge: Mapping[str, Any]) -> bool:
    """Whether the codec this station runs is known and can be encoded here."""

    codec = known_talkback_codec(entry, {"bridge": bridge})
    return codec is not None and _ENCODABLE.get(codec == "pcmu") is True
