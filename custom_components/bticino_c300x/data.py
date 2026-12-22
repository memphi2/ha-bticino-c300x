"""Runtime data models for BTicino C300X."""

from __future__ import annotations

from asyncio import Task
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .call_registry import C300XCallRegistry
from .callback_target import (
    callback_url_host_type,
    callback_url_scheme,
)
from .media_timeline import C300XMediaTimeline
from .media_watchdog import AgentCpuWatchdog
from .qml_status_watch import QmlStatusWatch
from .setup_reads import SetupReads
from .system_metrics_cache import SystemMetricsCache

if TYPE_CHECKING:
    from .agent_update import AgentUpdateState
    from .api import C300XAgentApi
    from .assist_satellite import C300XAssistSatellite
    from .display_notifications import DisplayNotifications
    from .legacy_registry_identity import LegacyRegistryProof
    from .speaker_queue import SpeakerQueue
    from .stair_light import StairLightTimer


@dataclass(slots=True)
class C300XOperationDiagnostics:
    """Safe runtime diagnostics for one integration-side operation."""

    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_error: str | None = None

    def mark_attempt(self, now: datetime) -> None:
        """Record that the operation was attempted."""

        self.last_attempt_at = now

    def mark_success(self, now: datetime) -> None:
        """Record that the operation completed successfully."""

        self.last_success_at = now
        self.last_error = None

    def mark_failure(self, error: str, now: datetime) -> None:
        """Record the safe reason for the last failed operation."""

        self.last_failure_at = now
        self.last_error = error


@dataclass(slots=True)
class C300XCallbackDiagnostics(C300XOperationDiagnostics):
    """Safe callback-target diagnostics without exposing callback URLs."""

    callback_scheme: str | None = None
    callback_host_type: str | None = None

    def mark_callback_attempt(self, callback_url: str, now: datetime) -> None:
        """Record a callback operation attempt without storing the URL."""

        self.mark_attempt(now)
        self.callback_scheme = callback_url_scheme(callback_url)
        self.callback_host_type = callback_url_host_type(callback_url)


@dataclass(slots=True)
class C300XConnectionState:
    """Runtime connection state for the device agent."""

    available: bool = True
    authentication_failed: bool = False
    connection_state: str = "connected"
    reconnect_count: int = 0
    last_connection_stage: str | None = None
    last_reconnect_reason: str | None = None
    last_connection_error: str | None = None
    next_reconnect_delay_seconds: int | None = None
    was_reconnecting: bool = False
    expire_unavailable: Callable[[], None] | None = None
    event_subscription_id: str | None = None
    event_subscription_event_count: int | None = None
    event_subscription_callback_scheme: str | None = None
    event_subscription_callback_host_type: str | None = None
    event_subscription_last_attempt_at: datetime | None = None
    event_subscription_last_success_at: datetime | None = None
    event_subscription_last_failure_at: datetime | None = None
    event_subscription_last_error: str | None = None
    # HA answers only on https and no local host name for it is known.
    event_subscription_no_local_address: bool = False
    # The failed last delivery the agent reports for the subscription in use.
    event_subscription_delivery_error: str | None = None

    def mark_connected(self) -> None:
        """Mark the agent as connected and count recovered reconnects."""

        if self.authentication_failed:
            return
        if self.was_reconnecting:
            self.reconnect_count += 1
        self.available = True
        self.connection_state = "connected"
        self.next_reconnect_delay_seconds = None
        self.was_reconnecting = False
        if self.expire_unavailable:
            self.expire_unavailable()
            self.expire_unavailable = None

    def mark_reconnecting(
        self,
        reason: str,
        next_delay_seconds: int,
        error: str | None = None,
    ) -> None:
        """Mark a reconnectable outage while preserving short grace availability."""

        if self.authentication_failed:
            return
        self.connection_state = "reconnecting" if self.available else "disconnected"
        self.last_connection_stage = _connection_stage_from_reason(reason)
        self.last_reconnect_reason = reason
        self.last_connection_error = error or reason
        self.next_reconnect_delay_seconds = next_delay_seconds
        self.was_reconnecting = True

    def mark_unavailable(self) -> None:
        """Mark the agent disconnected after reconnect grace expires."""

        self.available = False
        self.connection_state = "disconnected"

    def mark_event_subscription_attempt(
        self,
        callback_url: str,
        event_count: int,
        now: datetime,
    ) -> None:
        """Record a safe event-subscription registration attempt."""

        self.event_subscription_event_count = max(0, event_count)
        self.event_subscription_callback_scheme = callback_url_scheme(callback_url)
        self.event_subscription_callback_host_type = callback_url_host_type(callback_url)
        self.event_subscription_last_attempt_at = now

    def mark_event_subscription_success(
        self,
        subscription_id: str | None,
        event_count: int,
        callback_url: str,
        now: datetime,
    ) -> None:
        """Record safe metadata for a successful event subscription."""

        self.mark_event_subscription_attempt(callback_url, event_count, now)
        self.event_subscription_id = subscription_id
        self.event_subscription_last_success_at = now
        self.event_subscription_last_error = None

    def mark_event_subscription_failure(
        self,
        now: datetime,
        error: str | None = None,
    ) -> None:
        """Record that event subscription setup failed."""

        self.event_subscription_last_failure_at = now
        self.event_subscription_last_error = error


def _connection_stage_from_reason(reason: str) -> str:
    """Return a stable operator-facing connection stage for diagnostics."""

    if reason == "event_subscription_registration":
        return "event_subscription"
    if reason.endswith(("Error", "Timeout")):
        return "agent_api"
    return reason or "unknown"


@dataclass(slots=True)
class C300XEventState:
    """Runtime state derived from device-agent push events."""

    video_available: bool = False
    video_window_available: bool = False
    video_stream_path: str | None = None
    smartphone_forwarding_mode: str | None = None
    # The codec the station runs (speex|pcmu), owned by audio_codec_cache.
    audio_codec: str | None = None
    ringer_muted: bool | None = None
    ringer_volume: int | None = None
    voicemail_available: bool | None = None
    voicemail_total: int | None = None
    voicemail_unread: int | None = None
    voicemail_read: int | None = None
    voicemail_newest_at: str | None = None
    memos_available: bool | None = None
    memos_total: int | None = None
    memos_text_total: int | None = None
    memos_voice_total: int | None = None
    memos_unread: int | None = None
    memos_read: int | None = None
    memos_newest_at: str | None = None
    last_event: str | None = None
    last_event_time: str | None = None
    event_sequence: int = 0
    stair_light_timer: StairLightTimer | None = None


@dataclass(slots=True)
class C300XRuntimeResources:
    """Own cancellable work and subscriptions for one config-entry lifetime."""

    closed: bool = False
    unregister_webhook: Callable[[], None] | None = None
    unregister_event_webhook: Callable[[], None] | None = None
    unregister_event_registration: Callable[[], None] | None = None
    on_runtime_registration_created: Callable[[], Awaitable[None]] | None = None
    display_bridge_registration_pending: bool = False
    unregister_display_bridge_updates: Callable[[], None] | None = None
    close_display_notifications: Callable[[], None] | None = None
    prepare_doorbell_video_stop: Callable[..., Awaitable[None]] | None = None
    # Ends Home Assistant's own stream worker of the station camera.
    stop_doorbell_ha_stream: Callable[[], Awaitable[None]] | None = None
    prepare_home_call_stop: Callable[[], Awaitable[None]] | None = None
    media_session_count: Callable[[], int] | None = None
    # The same without the ring previews that only watch: who is in a call or about to be.
    media_talk_session_count: Callable[[], int] | None = None
    # Each open fixed camera's close, with the reason its viewers are told.
    fixed_view_closers: dict[object, Callable[[str], None]] = field(default_factory=dict)
    on_demand_capture_active: bool = False
    on_demand_capture_task: Task[Any] | None = None
    ring_capture_task: Task[Any] | None = None
    media_stop_counts: dict[str, int] = field(default_factory=dict)
    agent_cpu_watchdog_task: Task[None] | None = None
    answering_machine_messages_refresh_task: Task[None] | None = None
    startup_sync_task: Task[None] | None = None
    memos_refresh_task: Task[None] | None = None
    c100x_display_task: Task[None] | None = None
    pending_message_refreshes: set[str] = field(default_factory=set)

    def close(self) -> None:
        """Release callbacks and tasks once; never invoke media/device commands."""

        self.closed = True
        callbacks = (
            self.close_display_notifications,
            self.unregister_event_registration,
            self.unregister_display_bridge_updates,
            self.unregister_event_webhook,
            self.unregister_webhook,
        )
        tasks = (
            self.on_demand_capture_task,
            self.ring_capture_task,
            self.memos_refresh_task,
            self.answering_machine_messages_refresh_task,
            self.startup_sync_task,
            self.agent_cpu_watchdog_task,
            self.c100x_display_task,
        )
        self.unregister_event_registration = None
        self.close_display_notifications = None
        self.unregister_display_bridge_updates = None
        self.unregister_event_webhook = None
        self.unregister_webhook = None
        self.on_runtime_registration_created = None
        self.display_bridge_registration_pending = False
        self.prepare_doorbell_video_stop = None
        self.stop_doorbell_ha_stream = None
        self.prepare_home_call_stop = None
        self.media_session_count = None
        self.media_talk_session_count = None
        self.on_demand_capture_active = False
        self.on_demand_capture_task = None
        self.ring_capture_task = None
        # Active stop contexts keep their old counter map until their finally.
        self.media_stop_counts = {}
        # Forgotten, not called: a closer would tell the viewers of a view nobody took over.
        self.fixed_view_closers.clear()
        self.memos_refresh_task = None
        self.pending_message_refreshes.clear()
        self.answering_machine_messages_refresh_task = None
        self.startup_sync_task = None
        self.agent_cpu_watchdog_task = None
        self.c100x_display_task = None
        errors: list[Exception] = []
        for cancel in callbacks:
            if cancel is not None:
                try:
                    cancel()
                except Exception as err:
                    errors.append(err)
        for task in tasks:
            if task is not None and not task.cancelling():
                task.cancel()
        if errors:
            raise ExceptionGroup("Failed to release C300X runtime resources", errors)


@dataclass(slots=True)
class C300XRuntimeDiagnostics:
    """Diagnostic snapshots, observations and operation results, without live tasks."""

    display_bridge_diagnostics: C300XCallbackDiagnostics = field(
        default_factory=C300XCallbackDiagnostics
    )
    qml_patch_diagnostics: C300XOperationDiagnostics = field(
        default_factory=C300XOperationDiagnostics
    )
    agent_diagnostics: Mapping[str, Any] = field(default_factory=dict)
    # Media observations can be newer than the last full diagnostics snapshot.
    agent_media_facts: Mapping[str, Any] = field(default_factory=dict)
    agent_media_facts_updated_at: datetime | None = None
    agent_diagnostics_updated_at: datetime | None = None
    agent_diagnostics_updated_by: str | None = None
    agent_diagnostics_change_reason: str | None = None
    # When Home Assistant saw the station leave idle; a snapshot read since
    # then speaks for the call the station still reports.
    station_call_since: datetime | None = None
    agent_diagnostics_refresh_revision: int = 0
    agent_diagnostics_refresh_scheduled: bool = False
    # Agent process restarts are not proof of a device reboot.
    agent_restart_count: int = 0
    # When the running agent started, from its uptime; it moves only with a restart.
    agent_started_at: datetime | None = None


@dataclass(slots=True)
class BticinoC300XRuntimeData:
    """Live state and explicit resource/diagnostic owners for one config entry."""

    api: C300XAgentApi
    event_state: C300XEventState
    connection_state: C300XConnectionState
    capabilities: dict[str, Any]
    agent_info: Mapping[str, Any]
    loaded_platforms: tuple[str, ...]
    system_metrics: dict[str, Any] = field(default_factory=dict)
    system_metrics_updated_at: datetime | None = None
    system_metrics_cache: SystemMetricsCache = field(default_factory=SystemMetricsCache)
    agent_cpu_watchdog: AgentCpuWatchdog = field(default_factory=AgentCpuWatchdog)
    answering_machine_messages: dict[str, Any] = field(default_factory=dict)
    answering_machine_messages_updated_at: datetime | None = None
    memos: dict[str, Any] = field(default_factory=dict)
    memos_updated_at: datetime | None = None
    activations: dict[str, Any] = field(default_factory=dict)
    inventory_devices: set[tuple[str, str]] = field(default_factory=set)
    card_offer_sync_pending: bool = False
    # The agent was told every live camera address since this entry loaded.
    live_cameras_named: bool = False
    saved_inventory_bindings: set[tuple[str, str, str]] = field(default_factory=set)
    absent_inventory_identifiers: set[tuple[str, str]] = field(default_factory=set)
    # (kind, address) of the accessory devices a named camera was placed on.
    accessory_cameras: set[tuple[str, str]] = field(default_factory=set)
    outdoor_firmware_classes: dict[str, str] = field(default_factory=dict)
    qml_patch_status: dict[str, Any] = field(default_factory=dict)
    qml_patch_status_updated_at: datetime | None = None
    qml_status_watch: QmlStatusWatch = field(default_factory=QmlStatusWatch)
    device_user_status: dict[str, Any] = field(default_factory=dict)
    device_user_status_updated_at: datetime | None = None
    # Last SSH state the SSH switch read: who keeps SSH running, if not the station.
    ssh_status: dict[str, Any] = field(default_factory=dict)
    self_test_status: Mapping[str, Any] = field(default_factory=dict)
    self_test_status_updated_at: datetime | None = None
    display_image_base_url: str = ""
    display_bridge_alarm_notify_pending: bool = False
    display_bridge_notify_dirty: bool = False
    display_bridge_notify_messages: bool = False
    # The station said no page waits for dashboard changes; its next display
    # request (counted, so an answer older than a request is void) ends that.
    display_bridge_alarm_unheard: bool = False
    display_bridge_requests: int = 0
    display_unread_claim_possible: bool = False
    display_notifications: DisplayNotifications | None = None
    # The station's speaker, where the agent can play sound.
    speaker_queue: SpeakerQueue | None = None
    # The Smart Home panel, where the agent runs it and the package carries it.
    smart_home: Any = None
    # The loaded Assist satellite entity, which its button starts.
    assist_satellite: C300XAssistSatellite | None = None
    media_timeline: C300XMediaTimeline = field(default_factory=C300XMediaTimeline)
    calls: C300XCallRegistry = field(default_factory=C300XCallRegistry)
    agent_update_state: AgentUpdateState | None = None
    # This setup's proof that the entry under the old shared name owns the station; none: its identity stays.
    legacy_registry_proof: LegacyRegistryProof | None = None
    # A failed door-level write was logged as a warning; repeats log at debug.
    doorstation_audio_level_failed: bool = False
    # Whether the agent reports the hum filter of the door sound; None: not read yet.
    doorstation_hum_filter_supported: bool | None = None
    # Whether the agent sets learned hum notches; None: not read yet.
    doorstation_hum_notch_supported: bool | None = None
    resources: C300XRuntimeResources = field(default_factory=C300XRuntimeResources)
    # Station answers the entities of one setup share.
    setup_reads: SetupReads = field(default_factory=SetupReads)
    diagnostics: C300XRuntimeDiagnostics = field(
        default_factory=C300XRuntimeDiagnostics
    )
