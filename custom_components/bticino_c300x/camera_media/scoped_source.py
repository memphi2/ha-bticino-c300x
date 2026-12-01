"""HA stream lifecycle for cameras bound to one exact station source."""

from __future__ import annotations

from abc import abstractmethod
from asyncio import Task
from collections.abc import Callable
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode, urlsplit

from homeassistant.components.camera.webrtc import (
    DATA_WEBRTC_PROVIDERS,
    CameraWebRTCProvider,
    WebRTCAnswer,
    WebRTCMessage,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from webrtc_models import RTCIceCandidateInit

from ..config_snapshots import snapshot_options
from ..media_history_scoped import Scope
from ..scoped_camera_stills import (
    async_scoped_camera_image,
    scoped_camera_image_metadata,
)
from ..scoped_media_index import MediaOrigin
from ..snapshots import SIGNAL_SNAPSHOT_CHANGED, get_snapshots
from .ha_compat import (
    WebRTCError,
    WebRTCSendMessage,
    async_get_supported_webrtc_provider,
)
from .ha_stream import ManagedStreamCamera
from .scoped_snapshot import async_capture_scoped_snapshot
from .session_lifecycle import closed_notice
from .view_takeover import async_take_view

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
    current: Callable[[], bool] | None = None
    send: WebRTCSendMessage | None = None
    live: bool = True  # The live source's view, not a ring preview.
    provider: CameraWebRTCProvider | None = None
    ready: bool = False
    answered: bool = False
    accepted: bool = False
    candidates: list[RTCIceCandidateInit] = field(default_factory=list)
    snapshot: Task[None] | None = None


_OFFER_SOURCE: ContextVar[tuple[ScopedSourceCamera, Callable[[], str | None]] | None] = ContextVar(
    "c300x_fixed_offer_source", default=None,
)


class ScopedSourceCamera(ManagedStreamCamera):
    """Each fixed camera is opened by WebRTC, never by an auto-retrying HLS worker."""

    _unrecorded_attributes = frozenset({"snapshot_latest", "snapshot_captured_at", "live_view"})

    def __init__(self, entry: BticinoC300XConfigEntry, scope: Scope) -> None:
        super().__init__()
        self._fixed_offers: dict[str, _Offer] = {}
        self._still_entry = entry
        self._still_scope = scope
        self._still_metadata: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._still_metadata = scoped_camera_image_metadata(self.hass, self._still_entry, self._still_scope)
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SNAPSHOT_CHANGED, self._refresh_still))
        resources = getattr(getattr(self._still_entry, "runtime_data", None), "resources", None)
        closers = getattr(resources, "fixed_view_closers", None)
        if isinstance(closers, dict):
            closers[self] = self._close_taken_over

            def forget() -> None:
                closers.pop(self, None)

            self.async_on_remove(forget)

    @callback
    def _refresh_still(self, entry_id: str) -> None:
        if entry_id != self._still_entry.entry_id:
            return
        metadata = scoped_camera_image_metadata(self.hass, self._still_entry, self._still_scope)
        if metadata != self._still_metadata:
            self._still_metadata = metadata
            self.async_write_ha_state()

    @property
    def entity_picture(self) -> str | None:  # type: ignore[override]
        entity_id = getattr(self, "entity_id", None)
        if self._source_removed or not entity_id or not (image := self._still_metadata.get("snapshot_latest")):
            return None
        # HA's own proxy address (its format differs between HA versions); the
        # still's name in it makes HA's frontend fetch each new still.
        base = super().entity_picture
        return f"{base}{'&' if '?' in base else '?'}{urlencode({'v': image})}"

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        """Serve this camera's own latest retained still; never contact the station."""
        if self._source_removed:
            return None
        image = await async_scoped_camera_image(self.hass, self._still_entry, self._still_scope)
        return None if self._source_removed else image

    @abstractmethod
    def _source(self) -> str | None:
        """Return the currently permitted station URL without contacting the station."""

    def _live_source(self) -> str | None:
        return None if self._source_removed else self._source()

    async def stream_source(self) -> str | None:
        """The plain source URL, the same for every consumer whatever its offer.

        HA re-adds the go2rtc stream when no producer reports this exact URL,
        and a running go2rtc RTSP producer reports its URL without the
        `#...` options. A fragment would open a second producer, a second
        connection to the agent, on every offer during a view. go2rtc asks an
        RTSP source for its backchannel without one.
        """
        context = _OFFER_SOURCE.get()
        if context is not None and context[0] is self:
            return context[1]()
        return self._live_source()

    async def async_create_stream(self) -> Stream | None:
        """Do not create a PyAV worker for HA stream requests or preload."""
        return None

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage,
    ) -> None:
        await self._async_fixed_offer(offer_sdp, session_id, send_message, self._live_source)

    async def _async_fixed_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage,
        source_for_offer: Callable[[], str | None], *, save_still: bool = True,
    ) -> None:
        source = source_for_offer()
        if source is None or session_id in self._fixed_offers or len(self._fixed_offers) >= 8:
            raise HomeAssistantError("Fixed camera unavailable")
        offer = self._fixed_offers[session_id] = _Offer(send=send_message, live=save_still)

        def current() -> bool:
            return self._fixed_offers.get(session_id) is offer and source_for_offer() == source

        offer.current = current

        @callback
        def deliver(message: WebRTCMessage) -> None:
            if current():
                if isinstance(message, WebRTCError):
                    self.close_webrtc_session(session_id)
                send_message(message)
                if isinstance(message, WebRTCAnswer) and message.answer and not offer.answered:
                    offer.answered = True
                    if offer.live:
                        self._live_view_changed()
                    if save_still:
                        self._schedule_still(offer, current)

        completed = False
        try:
            # The station shows one view: a live view of another unit ends; one of this unit is joined.
            if urlsplit(source).path.endswith("/video"):
                await async_take_view(self._still_entry.runtime_data, source, self)
                if not current():
                    return
            provider = await async_get_supported_webrtc_provider(self.hass, source)
            if not current():
                return
            if provider is None:
                raise HomeAssistantError("No Home Assistant WebRTC provider is available for this camera")
            offer.provider = provider
            token = _OFFER_SOURCE.set((self, source_for_offer))
            try:
                await provider.async_handle_async_webrtc_offer(self, offer_sdp, session_id, deliver)
            finally:
                _OFFER_SOURCE.reset(token)
            if current():
                offer.ready = True
                for candidate in offer.candidates:
                    if not current():
                        break
                    await provider.async_on_webrtc_candidate(session_id, candidate)
                offer.candidates.clear()
                if current():
                    offer.accepted = True
                    if save_still:
                        self._schedule_still(offer, current)
            completed = True
        finally:
            if not completed or not current():
                if self._fixed_offers.get(session_id) is offer:
                    self._fixed_offers.pop(session_id)
                    if offer.live and offer.answered:
                        self._live_view_changed()
                # A provider may have registered the session after close, while awaiting its offer.
                if offer.provider is not None:
                    offer.provider.async_close_session(session_id)

    @callback
    def _schedule_still(self, offer: _Offer, offer_current: Callable[[], bool]) -> None:
        if not offer.accepted or not offer.answered or offer.snapshot is not None:
            return
        entry, scope, provider = self._still_entry, self._still_scope, offer.provider
        runtime = getattr(entry, "runtime_data", None)
        manager = get_snapshots(self.hass, entry.entry_id)
        if runtime is None or provider is None or manager is None or manager.entry is not entry:
            return
        api = runtime.api
        origin = MediaOrigin(**{scope.key: scope.value})
        if origin.fields() is None:
            return

        def current() -> bool:
            return (
                offer_current() and offer.provider is provider
                and any(active is provider for active in self.hass.data.get(DATA_WEBRTC_PROVIDERS, ()))
                and source_runtime_online(entry, runtime)
                and runtime.api is api
                and runtime.capabilities.get("scoped_video_snapshot") is True
                and get_snapshots(self.hass, entry.entry_id) is manager
                and not manager.closed and manager.enabled and not manager.capture.blocked
            )

        if current():
            offer.snapshot = entry.async_create_background_task(
                self.hass, async_capture_scoped_snapshot(manager, api, origin, snapshot_options(entry), current),
                f"scoped_snapshot_{entry.entry_id}", eager_start=False,
            )

    async def async_on_webrtc_candidate(self, session_id: str, candidate: RTCIceCandidateInit) -> None:
        if (offer := self._fixed_offers.get(session_id)) is None or offer.current is None or not offer.current():
            return
        if offer.ready and offer.provider is not None:
            await offer.provider.async_on_webrtc_candidate(session_id, candidate)
        elif len(offer.candidates) < 32:
            offer.candidates.append(candidate)

    @property
    def _live_view(self) -> bool:
        """A view of the live source answered here and still open."""
        return any(offer.live and offer.answered for offer in self._fixed_offers.values())

    @callback
    def _live_view_changed(self) -> None:
        if self.hass is not None and self.entity_id is not None and self.platform is not None:
            self.async_write_ha_state()

    @callback
    def close_webrtc_session(self, session_id: str) -> None:
        if (offer := self._fixed_offers.pop(session_id, None)) is None:
            return
        if offer.live and offer.answered:
            self._live_view_changed()
        if offer.snapshot is not None:
            offer.snapshot.cancel()
        if offer.provider is not None:
            offer.provider.async_close_session(session_id)

    @callback
    def _close_taken_over(self, reason: str) -> None:
        for session_id, offer in tuple(self._fixed_offers.items()):
            if offer.send is not None:
                with suppress(Exception):
                    offer.send(closed_notice(reason))
            self.close_webrtc_session(session_id)

    @callback
    def _close_fixed_offers(self) -> None:
        for session_id in tuple(self._fixed_offers):
            self.close_webrtc_session(session_id)

    @callback
    def _close_retired_fixed_offers(self) -> None:
        for session_id, offer in tuple(self._fixed_offers.items()):
            if offer.current is not None and not offer.current():
                self.close_webrtc_session(session_id)

    async def async_will_remove_from_hass(self) -> None:
        self._close_fixed_offers()
        await super().async_will_remove_from_hass()
