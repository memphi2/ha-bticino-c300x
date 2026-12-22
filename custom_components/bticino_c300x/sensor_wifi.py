"""Wi-Fi link sensors, filled from the agent's system metrics snapshot."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT

from .entry_types import BticinoC300XConfigEntry
from .sensor_metric_base import C300XSystemMetricSensor
from .system_metrics import metrics_are_fresh


def wifi_band(frequency_mhz: object) -> str | None:
    """Name the band of the primary channel's frequency."""

    if isinstance(frequency_mhz, bool) or not isinstance(frequency_mhz, int):
        return None
    if 2400 <= frequency_mhz < 2500:
        return "2.4 GHz"
    if 4900 <= frequency_mhz < 5925:
        return "5 GHz"
    if 5925 <= frequency_mhz <= 7125:
        return "6 GHz"
    return None


class _WifiMetricSensor(C300XSystemMetricSensor):
    """A missing Wi-Fi value is the kernel's answer, not a gap to fetch again."""

    def _needs_recovery_refresh(self) -> bool:
        return (
            not metrics_are_fresh(self._entry)
            or not getattr(self, "_attr_available", True)
            or not bool(self._entry.runtime_data.system_metrics)
        )


class C300XWifiSignalSensor(_WifiMetricSensor):
    """Signal of the access point as the station receives it."""

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_translation_key = "wifi_signal"
    _metric_key = "wifi_signal_dbm"
    _unrecorded_attributes = frozenset({"transmit_rate_mbps", "receive_rate_mbps"})

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "wifi_signal")

    @property
    def native_value(self) -> int | None:
        return self._metrics.get("wifi_signal_dbm")

    @property
    def extra_state_attributes(self) -> dict[str, float | str | None]:
        frequency = self._metrics.get("wifi_frequency_mhz")
        return {
            "frequency_mhz": frequency,
            "band": wifi_band(frequency),
            "transmit_rate_mbps": self._metrics.get("wifi_tx_bitrate_mbps"),
            "receive_rate_mbps": self._metrics.get("wifi_rx_bitrate_mbps"),
        }
