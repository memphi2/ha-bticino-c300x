"""HA stream lifecycle for cameras bound to one exact station source."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from homeassistant.components.camera.webrtc import CameraWebRTCProvider, WebRTCMessage
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from webrtc_models import RTCIceCandidateInit

from .ha_compat import (
    WebRTCError,
    WebRTCSendMessage,
    async_get_supported_webrtc_provider,
)
from .ha_stream import ManagedStreamCamera

if TYPE_CHECKING:
    from homeassistant.components.stream import Stream

    from ..data import BticinoC300XRuntimeData
    from ..entry_types import BticinoC300XConfigEntry


def source_runtime_online(entry: BticinoC300XConfigEntry, runtime: BticinoC300XRuntimeData) -> bool:
    """Reject a disconnected, unloading or replaced owner of a fixed source."""
    return (
        getattr(entry, "runtime_data", None) is runtime
        and getattr(entry, "state", None) in (None, ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.LOADED)
        and runtime.connection_state.available
    )


@dataclass
class _Offer:
    provider: CameraWebRTCProvider | None = None
    ready: bool = False
    candidates: list[RTCIceCandidateInit] = field(default_factory=list)


class ScopedSourceCamera(ManagedStreamCamera):
    """Each fixed camera is opened by WebRTC, never by an auto-retrying HLS worker."""

    def __init__(self) -> None:
        super().__init__()
        self._fixed_offers: dict[str, _Offer] = {}

    @abstractmethod
    def _source(self) -> str | None:
        """Return the currently permitted station URL without contacting the station."""

    def _live_source(self) -> str | None:
        return None if self._source_removed else self._source()

    async def stream_source(self) -> str | None:
        return self._live_source()

    async def async_create_stream(self) -> Stream | None:
        """Do not create a PyAV worker for HA stream requests or preload."""
        return None

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage,
    ) -> None:
        source = self._live_source()
        if source is None or session_id in self._fixed_offers or len(self._fixed_offers) >= 8:
            raise HomeAssistantError("Fixed camera unavailable")
        offer = self._fixed_offers[session_id] = _Offer()

        def current() -> bool:
            return self._fixed_offers.get(session_id) is offer and self._live_source() == source

        @callback
        def deliver(message: WebRTCMessage) -> None:
            if current():
                if isinstance(message, WebRTCError):
                    self.close_webrtc_session(session_id)
                send_message(message)

        completed = False
        try:
            provider = await async_get_supported_webrtc_provider(self.hass, source)
            if not current():
                return
            if provider is None:
                raise HomeAssistantError("No Home Assistant WebRTC provider is available for this camera")
            offer.provider = provider
            await provider.async_handle_async_webrtc_offer(self, offer_sdp, session_id, deliver)
            if current():
                offer.ready = True
                for candidate in offer.candidates:
                    if not current():
                        break
                    await provider.async_on_webrtc_candidate(session_id, candidate)
                offer.candidates.clear()
            completed = True
        finally:
            if not completed or not current():
                if self._fixed_offers.get(session_id) is offer:
                    self._fixed_offers.pop(session_id)
                # A provider may have registered the session after close, while awaiting its offer.
                if offer.provider is not None:
                    offer.provider.async_close_session(session_id)

    async def async_on_webrtc_candidate(self, session_id: str, candidate: RTCIceCandidateInit) -> None:
        if (offer := self._fixed_offers.get(session_id)) is None or self._live_source() is None:
            return
        if offer.ready and offer.provider is not None:
            await offer.provider.async_on_webrtc_candidate(session_id, candidate)
        elif len(offer.candidates) < 32:
            offer.candidates.append(candidate)

    @callback
    def close_webrtc_session(self, session_id: str) -> None:
        if (offer := self._fixed_offers.pop(session_id, None)) is not None and offer.provider is not None:
            offer.provider.async_close_session(session_id)

    @callback
    def _close_fixed_offers(self) -> None:
        for session_id in tuple(self._fixed_offers):
            self.close_webrtc_session(session_id)

    async def async_will_remove_from_hass(self) -> None:
        self._close_fixed_offers()
        await super().async_will_remove_from_hass()
