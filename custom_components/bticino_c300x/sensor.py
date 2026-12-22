"""Sensors for BTicino C300X."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, ClassVar, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfInformation,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .agent_contracts import OutdoorUnit
from .api import C300XAgentApiError
from .capabilities import (
    answering_machine_messages_supported,
    capability_is_supported,
    memos_supported,
    voice_memos_supported,
)
from .const import (
    EVENT_AGENT_EVENT_RECEIVED,
    SIGNAL_AGENT_INFO_CHANGED,
    SIGNAL_CONNECTION_STATE_CHANGED,
    SIGNAL_FORWARDING_CHANGED,
    SIGNAL_PANEL_HELD_CHANGED,
)
from .entity import C300XEntity
from .entry_config import visitor_ai_configured
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .hum_profile import async_hum_profile_sensors
from .inventory_sensors import inventory_address_sensors
from .media_readiness import MEDIA_READINESS_STATUS_OPTIONS, media_readiness
from .memos import latest_memo_attributes
from .message_refresh import async_refresh_messages
from .message_transcript import get_message_transcripts, latest_transcript_attributes
from .panel_agent import panel_status
from .sensor_metric_base import (
    C300XSystemMetricSensor,
    EntityStateSnapshot,
)
from .sensor_wifi import C300XWifiSignalSensor
from .session_sensors import ActiveSessionSensor, MissedCallsSensor
from .station_call_state import C300XStationCallStateSensor
from .stored_items import MEMO_ITEMS, VIDEO_MESSAGE_ITEMS, StoredItemsSpec
from .unit_entity import async_track_outdoor_units
from .unit_platforms import C300XUnitCallSensor
from .value_parsing import (
    freeze_state_value as _freeze_state_value,
)
from .video_messages import (
    latest_video_message,
    latest_video_message_attributes,
)
from .visitor_description import C300XVisitorDescriptionSensor

PARALLEL_UPDATES = 1
_PERCENT = "%"


def _isoformat_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _agent_info_attributes(agent_info: Mapping[str, Any]) -> dict[str, Any]:
    """Return non-sensitive device-agent metadata for the status sensor."""

    version = agent_info.get("version")
    return {
        key: value
        for key, value in (
            ("agent_version", version),
            ("api_version", agent_info.get("api_version")),
            ("model", agent_info.get("model")),
            ("display_kind", agent_info.get("display_kind")),
            ("firmware", agent_info.get("firmware")),
        )
        if value is not None
    }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X sensors."""

    entities: list[SensorEntity] = [
        C300XAgentStatusSensor(entry),
        C300XMediaReadinessSensor(entry),
        *inventory_address_sensors(entry),
    ]
    metrics = _system_metrics_capability(entry)
    if metrics.get("cpu"):
        cpu_sensor = C300XDeviceCpuSensor(entry)
        entities.append(cpu_sensor)
    if metrics.get("temperature"):
        temperature_sensor = C300XDeviceTemperatureSensor(entry)
        entities.append(temperature_sensor)
    if metrics.get("memory"):
        memory_sensor = C300XDeviceMemorySensor(entry)
        entities.append(memory_sensor)
    if metrics.get("flash_writes"):
        entities.append(C300XFlashWritesSensor(entry))
    if metrics.get("boot_time"):
        entities.append(C300XStationStartedSensor(entry))
    if metrics and capability_is_supported(entry.runtime_data.capabilities, "wifi"):
        entities.append(C300XWifiSignalSensor(entry))
    if answering_machine_messages_supported(entry.runtime_data.capabilities):
        await async_refresh_messages(entry, "answering_machine_messages")
        # The latest stored message is written down once, if a speech-to-text entity is chosen.
        if (transcripts := get_message_transcripts(hass, entry.entry_id)) is not None:
            transcripts.check()
        message_sensor = C300XVoicemailMessagesSensor(entry)
        entities.append(message_sensor)
    if capability_is_supported(entry.runtime_data.capabilities, "calls"):
        entities.append(C300XStationCallStateSensor(entry))
        entities.extend((ActiveSessionSensor(entry), MissedCallsSensor(entry)))
    if memos_supported(entry.runtime_data.capabilities):
        await async_refresh_messages(entry, "memos")
        entities.append(C300XTextMemosSensor(entry))
        # A C100X records no voice memos: a count that stays 0 is not shown.
        if voice_memos_supported(entry.runtime_data.capabilities):
            entities.append(C300XVoiceMemosSensor(entry))
    if visitor_ai_configured(entry):
        entities.append(C300XVisitorDescriptionSensor(entry))
    entities.extend(await async_hum_profile_sensors(entry))
    async_add_entities(entities)
    if capability_is_supported(entry.runtime_data.capabilities, "doorbell_events"):

        def build(unit: OutdoorUnit) -> list[SensorEntity]:
            return [C300XUnitCallSensor(entry, unit)]

        async_track_outdoor_units(hass, entry, async_add_entities, build)


class C300XConnectionDiagnosticSensor(C300XEntity, SensorEntity):
    """Base class for device-agent connection diagnostic sensors.

    A connection signal arrives with every event renewal; it writes only a
    state that differs from the last one written. Attributes the recorder
    leaves out change with every read and alone are no new state.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry, key: str) -> None:
        super().__init__(entry, key)
        self._last_state_snapshot: EntityStateSnapshot | None = None

    @property
    def available(self) -> bool:
        """Keep connection diagnostics readable when the agent is offline."""

        return bool(getattr(self, "_attr_available", True))

    async def async_added_to_hass(self) -> None:
        """Subscribe to connection-state updates."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_CONNECTION_STATE_CHANGED,
                self._handle_connection_state_changed,
            )
        )

    @callback
    def _handle_connection_state_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id:
            self._async_write_ha_state_if_changed()

    def _state_snapshot(self) -> EntityStateSnapshot:
        attributes = {
            key: value
            for key, value in (self.extra_state_attributes or {}).items()
            if key not in self._unrecorded_attributes
        }
        return (self.native_value, self.available, _freeze_state_value(attributes))

    @callback
    def _async_write_ha_state_if_changed(self) -> None:
        snapshot = self._state_snapshot()
        if snapshot != self._last_state_snapshot:
            self._last_state_snapshot = snapshot
            self.async_write_ha_state()

    def _connection_state_value(self) -> str:
        state = self._entry.runtime_data.connection_state
        if not state.available:
            return "disconnected"
        return state.connection_state


class C300XAgentStatusSensor(C300XConnectionDiagnosticSensor):
    """Aggregated device-agent health status."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["ok", "warning", "error"]
    _attr_translation_key = "agent_status"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "agent_status")

    async def async_added_to_hass(self) -> None:
        """Subscribe to connection and agent-info updates."""

        await super().async_added_to_hass()
        for signal in (SIGNAL_AGENT_INFO_CHANGED, SIGNAL_PANEL_HELD_CHANGED):
            self.async_on_remove(
                async_dispatcher_connect(self.hass, signal, self._handle_agent_info_changed)
            )

    @property
    def native_value(self) -> str:
        """Return an operator-friendly agent health state."""

        connection_state = self._connection_state_value()
        if connection_state == "disconnected":
            return "error"
        if connection_state == "reconnecting":
            return "warning"
        if self._agent_update_required():
            return "warning"
        return "ok"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return safe status context without secrets or callback URLs."""

        state = self._entry.runtime_data.connection_state
        agent_info = self._entry.runtime_data.agent_info
        update_state = getattr(self._entry.runtime_data, "agent_update_state", None)
        attrs: dict[str, Any] = {
            "reason": self._status_reason(),
            **_agent_info_attributes(agent_info),
            **panel_status(agent_info, getattr(self._entry.runtime_data, "smart_home", None)),
            "connection_state": self._connection_state_value(),
            "last_connection_stage": state.last_connection_stage,
            "last_connection_error": state.last_connection_error,
            "last_reconnect_reason": state.last_reconnect_reason,
            "next_reconnect_delay_seconds": state.next_reconnect_delay_seconds,
            "reconnect_count": state.reconnect_count,
            "agent_restart_count": getattr(
                self._entry.runtime_data.diagnostics, "agent_restart_count", 0
            ),
            "agent_started_at": _isoformat_or_none(
                getattr(self._entry.runtime_data.diagnostics, "agent_started_at", None)
            ),
            "media_watchdog_trigger_count": getattr(
                getattr(self._entry.runtime_data, "agent_cpu_watchdog", None),
                "trigger_count",
                0,
            ),
        }
        if update_state is not None:
            attrs.update(
                {
                    "agent_update_state": getattr(update_state, "state", None),
                    "agent_update_reason": getattr(update_state, "reason", None),
                    "installed_agent_version": getattr(update_state, "installed_version", None),
                    "available_agent_version": getattr(update_state, "available_version", None),
                }
            )
        return attrs

    def _agent_update_required(self) -> bool:
        update_state = getattr(self._entry.runtime_data, "agent_update_state", None)
        return bool(getattr(update_state, "update_required", False))

    def _status_reason(self) -> str:
        connection_state = self._connection_state_value()
        if connection_state == "disconnected":
            return "agent_disconnected"
        if connection_state == "reconnecting":
            return "agent_reconnecting"
        if self._agent_update_required():
            return "agent_update_required"
        return "agent_ok"

    @callback
    def _handle_agent_info_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id:
            self._async_write_ha_state_if_changed()


class C300XMediaReadinessSensor(C300XConnectionDiagnosticSensor):
    """Summarize whether C300X media features are ready for normal use."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = list(MEDIA_READINESS_STATUS_OPTIONS)
    _attr_translation_key = "media_readiness"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "media_readiness")

    async def async_added_to_hass(self) -> None:
        """Subscribe to connection and diagnostic updates used by readiness."""

        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_AGENT_EVENT_RECEIVED,
                self._handle_agent_event,
            )
        )
        for signal in (
            SIGNAL_AGENT_INFO_CHANGED,
            SIGNAL_FORWARDING_CHANGED,
        ):
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    signal,
                    self._handle_readiness_changed,
                )
            )

    def _state_snapshot(self) -> EntityStateSnapshot:
        readiness = media_readiness(self._entry)
        return (readiness["status"], self.available, _freeze_state_value(readiness))

    @property
    def native_value(self) -> str:
        """Return the aggregated media-readiness state."""

        return cast(str, media_readiness(self._entry)["status"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return non-sensitive readiness details."""

        readiness = media_readiness(self._entry)
        return {
            key: value
            for key, value in readiness.items()
            if key != "status"
        }

    @callback
    def _handle_readiness_changed(self, *args: Any) -> None:
        entry_id = args[0] if args else None
        if entry_id in (None, self._entry.entry_id):
            self._async_write_ha_state_if_changed()

    @callback
    def _handle_agent_event(self, event: Any) -> None:
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        if agent_event_key(event.data) == "smartphone_forwarding_changed":
            self._async_write_ha_state_if_changed()


class C300XDeviceTemperatureSensor(C300XSystemMetricSensor):
    """Device-agent host temperature sensor."""

    _attr_entity_registry_enabled_default = True
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1
    _attr_translation_key = "device_temperature"
    _metric_key = "temperature_c"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "device_temperature")

    @property
    def native_value(self) -> float | None:
        """Return the latest device temperature in Celsius."""

        return self._metrics.get("temperature_c")

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Return temperature source diagnostics."""

        return {"source": self._metrics.get("temperature_source")}


class C300XDeviceMemorySensor(C300XSystemMetricSensor):
    """Device-agent host memory usage sensor."""

    _attr_suggested_display_precision = 1
    _attr_native_unit_of_measurement = _PERCENT
    _attr_translation_key = "device_memory"
    _metric_key = "memory_usage_percent"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "device_memory")

    @property
    def native_value(self) -> float | None:
        """Return the latest memory usage percentage."""

        return self._metrics.get("memory_usage_percent")

    @property
    def extra_state_attributes(self) -> dict[str, int | None]:
        """Return memory counters in kB from /proc/meminfo."""

        return {
            "memory_total_kb": self._metrics.get("memory_total_kb"),
            "memory_available_kb": self._metrics.get("memory_available_kb"),
            "memory_used_kb": self._metrics.get("memory_used_kb"),
        }


class C300XFlashWritesSensor(C300XSystemMetricSensor):
    """What the station wrote to its flash since it started."""

    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfInformation.BYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.MEGABYTES
    _attr_suggested_display_precision = 1
    _attr_translation_key = "flash_writes"
    _metric_key = "flash_written_bytes"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "flash_writes")

    @property
    def native_value(self) -> int | None:
        return self._metrics.get("flash_written_bytes")

    @property
    def extra_state_attributes(self) -> dict[str, int | None]:
        """Written since the agent started, and what its overlay holds in memory."""

        return {
            "written_since_agent_start_bytes": self._metrics.get(
                "flash_written_since_agent_start_bytes"
            ),
            "overlay_ram_bytes": self._metrics.get("overlay_ram_bytes"),
        }


class C300XStationStartedSensor(C300XSystemMetricSensor):
    """When the station started last."""

    _attr_entity_registry_enabled_default = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_state_class = None
    _attr_translation_key = "station_started"
    _metric_key = "boot_time"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "station_started")

    @property
    def native_value(self) -> datetime | None:
        boot_time = self._metrics.get("boot_time")
        return datetime.fromtimestamp(boot_time, UTC) if isinstance(boot_time, int) else None


class C300XDeviceCpuSensor(C300XSystemMetricSensor):
    """Device-agent host CPU usage sensor."""

    _attr_entity_registry_enabled_default = True
    _attr_suggested_display_precision = 1
    _attr_native_unit_of_measurement = _PERCENT
    _attr_translation_key = "device_cpu"
    _metric_key = "cpu_usage_percent"
    # The load averages change with every sample: shown, not recorded.
    _unrecorded_attributes = frozenset({
        "load_1m_percent", "load_5m_percent", "load_15m_percent",
        "load_average_1m", "load_average_5m", "load_average_15m",
    })

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "device_cpu")

    @property
    def native_value(self) -> float | None:
        """Return the latest host CPU usage percentage."""

        return self._metrics.get("cpu_usage_percent")

    @property
    def extra_state_attributes(self) -> dict[str, float | int | None]:
        """Return the CPU count and the load averages, also per CPU."""

        return {
            "cpu_count": self._metrics.get("cpu_count"),
            "load_1m_percent": self._metrics.get("load_1m_percent"),
            "load_5m_percent": self._metrics.get("load_5m_percent"),
            "load_15m_percent": self._metrics.get("load_15m_percent"),
            "load_average_1m": self._metrics.get("load_1m"),
            "load_average_5m": self._metrics.get("load_5m"),
            "load_average_15m": self._metrics.get("load_15m"),
        }


class C300XStoredItemsSensor(C300XEntity, SensorEntity):
    """Base class for event-driven device-stored item metadata sensors."""

    _attr_should_poll = False
    _items_spec: ClassVar[StoredItemsSpec]

    def __init__(self, entry: BticinoC300XConfigEntry, key: str) -> None:
        super().__init__(entry, key)
        # A failed first read at setup is only recorded in the store. Take it
        # over, so the entity is unavailable instead of "unknown" and reads
        # again once the agent answers.
        items = getattr(entry.runtime_data, self._items_spec.payload_attr, None)
        if isinstance(items, dict) and items.get("available") is False:
            self._attr_available = False

    async def async_added_to_hass(self) -> None:
        """Subscribe to item change events."""

        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._items_spec.signal,
                self._handle_items_refreshed,
            )
        )

    async def async_update(self) -> None:
        """Refresh item metadata on explicit HA update requests."""

        # A sibling sensor may already have recovered the shared list.
        retry = getattr(self, "_attr_available", True) is False
        try:
            items = await self._items_spec.fetch(self._entry, retry_unavailable=retry)
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._attr_available = bool(items.get("available", True))
        if retry and hasattr(self, "hass"):
            # The delete buttons and the sibling sensors show the same store.
            async_dispatcher_send(self.hass, self._items_spec.signal, self._entry.entry_id)

    @property
    def _items(self) -> dict[str, Any]:
        return cast(
            dict[str, Any],
            getattr(self._entry.runtime_data, self._items_spec.payload_attr),
        )

    @callback
    def _handle_items_refreshed(self, entry_id: str) -> None:
        if entry_id != self._entry.entry_id:
            return
        self._attr_available = bool(self._items.get("available", True))
        self.async_write_ha_state()


class C300XVoicemailMessagesSensor(C300XStoredItemsSensor):
    """Total video messages stored on the device."""

    _attr_native_unit_of_measurement = "messages"
    _attr_translation_key = "voicemail_messages"
    _items_spec = VIDEO_MESSAGE_ITEMS
    # What a caller said is shown, not kept in the recorder's history.
    _unrecorded_attributes = frozenset({"latest_message_transcript"})

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "voicemail_messages")

    @property
    def native_value(self) -> int | None:
        """Return total video message count."""

        return self._items.get("total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return non-sensitive video message summary metadata."""

        items = self._items
        latest = latest_video_message(items)
        return {
            "newest_at": items.get("newest_at"),
            **latest_video_message_attributes(items, self._entry.entry_id, latest),
            **latest_transcript_attributes(
                getattr(self, "hass", None), self._entry.entry_id, latest,
            ),
        }


class C300XTextMemosSensor(C300XStoredItemsSensor):
    """Manual text memos stored on the device."""

    _attr_native_unit_of_measurement = "memos"
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "text_memos"
    _items_spec = MEMO_ITEMS
    _memo_kind = "text"
    _unrecorded_attributes = frozenset({"latest_text"})

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "text_memos")

    @property
    def native_value(self) -> int | None:
        """Return text memo count."""

        return self._items.get("text_total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return text memo counters and latest memo metadata."""

        return {
            "all_memos_total": self._items.get("total"),
            "newest_at": self._items.get("newest_at"),
            **latest_memo_attributes(
                self._items,
                self._memo_kind,
                include_text=True,
            ),
        }


class C300XVoiceMemosSensor(C300XStoredItemsSensor):
    """Manual voice memos stored on the device."""

    _attr_native_unit_of_measurement = "memos"
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "voice_memos"
    _items_spec = MEMO_ITEMS
    _memo_kind = "voice"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "voice_memos")

    @property
    def native_value(self) -> int | None:
        """Return voice memo count."""

        return self._items.get("voice_total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return voice memo counters and latest playable metadata."""

        return {
            "all_memos_total": self._items.get("total"),
            "newest_at": self._items.get("newest_at"),
            **latest_memo_attributes(
                self._items,
                self._memo_kind,
                entry_id=self._entry.entry_id,
            ),
        }


def _system_metrics_capability(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    metrics = capabilities.get("system_metrics") if isinstance(capabilities, dict) else None
    if not isinstance(metrics, dict) or not metrics.get("supported"):
        return {}
    return metrics
