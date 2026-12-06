"""Device control: forwarding, locks, stair light, ringer, activations, metrics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from ._api_calls import valid_intercom_call_id
from ._api_core import _SETUP_TIMEOUT, _C300XApiCore
from ._api_normalize import (
    _ok_response,
    normalize_activations,
    normalize_auth_config_status,
    normalize_ringer,
    normalize_smartphone_forwarding,
    normalize_smartphone_forwarding_mode,
    normalize_system_metrics,
    normalize_wifi,
)
from .agent_contracts import (
    AuthConfigStatus,
    CapabilityPayload,
    ForwardingStatus,
)
from .api_errors import (
    C300XAgentApiError,
    C300XAgentApiResponseError,
)
from .api_validation import (
    normalize_activation_id,
    normalize_stair_light_address,
)
from .device_activations import activation_items_json
from .value_parsing import (
    optional_mapping as _json_object,
)
from .value_parsing import (
    optional_string as _optional_string,
)


class _ApiDeviceMixin(_C300XApiCore):
    """Device control: forwarding, locks, stair light, ringer, activations, metrics."""

    async def async_validate_setup(self) -> CapabilityPayload:
        """Return agent/device metadata from `/api/v1/capabilities`."""

        data = await self._request_json(
            "GET",
            "/api/v1/capabilities",
            request_timeout=_SETUP_TIMEOUT,
        )
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("capabilities returned non-object JSON")
        agent = _json_object(data.get("agent"))
        device = _json_object(data.get("device"))
        capabilities = _json_object(data.get("capabilities"))
        return CapabilityPayload(
            raw=data,
            version=_optional_string(agent.get("version")),
            agent=agent,
            implementation=_optional_string(agent.get("implementation")),
            api_version=_optional_string(data.get("api_version")),
            device_id=_optional_string(device.get("id")),
            model=_optional_string(device.get("model")),
            firmware=_optional_string(device.get("firmware")),
            capabilities=capabilities,
            display_kind=_optional_string(device.get("display_kind")),
            camera=_optional_string(device.get("camera")),
            model_check=_optional_string(device.get("model_check")),
            board=_optional_string(device.get("board")),
            article=_optional_string(device.get("article")),
        )

    async def async_smartphone_forwarding_status(self) -> ForwardingStatus:
        """Return smartphone forwarding status."""

        data = await self._request_json("GET", "/api/v1/smartphone-forwarding")
        return normalize_smartphone_forwarding(data)

    async def async_set_smartphone_forwarding_mode(self, mode: str) -> ForwardingStatus:
        """Set the smartphone forwarding mode."""

        normalized_mode = normalize_smartphone_forwarding_mode(mode)
        data = await self._request_json(
            "POST",
            "/api/v1/smartphone-forwarding",
            json_data={"mode": normalized_mode},
        )
        return normalize_smartphone_forwarding(data)

    async def async_stair_light(self, address: str | None = None) -> dict[str, Any]:
        """Press and release the stair light; without an address at the agent's own.

        The answer names the address used: ``{"ok": true, "address": "11"}``.
        """

        body = {"address": normalize_stair_light_address(address)} if address else {}
        data = await self._request_json(
            "POST",
            "/api/v1/stair-light/actions/activate",
            json_data=body,
        )
        return _ok_response(data)

    async def async_station_inventory(self) -> Any:
        """Read the configured station records without invoking a device function."""

        return await self._request_json("GET", "/api/v1/station/inventory")

    async def async_activations(self) -> dict[str, Any]:
        """Return configured C300X device activations."""

        data = await self._request_json("GET", "/api/v1/activations")
        return normalize_activations(data)

    async def async_run_device_activation(self, activation_id: str) -> dict[str, Any]:
        """Run one configured C300X device activation."""

        normalized_activation_id = normalize_activation_id(activation_id)
        data = await self._request_json(
            "POST",
            (
                "/api/v1/activations/"
                f"{quote(normalized_activation_id, safe='')}/actions/run"
            ),
        )
        return _ok_response(data)

    async def async_intercom_call(self, peer: str, *, kind: str) -> dict[str, Any]:
        """Call only an intercom unit of the expected kind at the exact address."""

        if kind not in ("internal", "external"):
            raise C300XAgentApiError("A peer call requires an internal or external intercom unit")
        data = await self._request_json(
            "POST", "/api/v1/intercom/actions/call", json_data={"kind": kind, "address": peer}
        )
        return _ok_response(data)

    async def async_intercom_call_every_unit(self, kind: str) -> dict[str, Any]:
        """Make the station call every indoor unit: ``kind`` ``general`` (general call) or ``pager``."""

        data = await self._request_json(
            "POST", "/api/v1/intercom/actions/call", json_data={"kind": kind}
        )
        return _ok_response(data)

    async def async_intercom_hangup(self) -> dict[str, Any]:
        """Make the station end its live intercom call, with whichever unit."""

        data = await self._request_json("POST", "/api/v1/intercom/actions/hangup", json_data={})
        return _ok_response(data)

    async def async_intercom_hangup_call(self, call_id: str) -> dict[str, Any]:
        """End only the displayed intercom instance, never the station-wide action."""
        if not valid_intercom_call_id(call_id):
            raise C300XAgentApiError("Invalid intercom call id")
        return _ok_response(await self._request_json(
            "POST", f"/api/v1/intercom/calls/{call_id}/actions/hangup", json_data={},
        ))

    async def async_ringer_status(self) -> dict[str, Any]:
        """Return ringer mute and volume status."""

        try:
            data = await self._request_json("GET", "/api/v1/ringer")
        except C300XAgentApiError:
            data = await self._request_json("GET", "/api/v1/state")
        return normalize_ringer(data)

    async def async_system_metrics(self) -> dict[str, Any]:
        """Return low-frequency device-agent system metrics."""

        data = await self._request_json("GET", "/api/v1/system/metrics")
        return normalize_system_metrics(data)

    async def async_wifi_status(self) -> dict[str, Any]:
        """Return the Wi-Fi link facts and the power save setting."""

        return normalize_wifi(await self._request_json("GET", "/api/v1/wifi"))

    async def async_set_wifi_power_save(self, enabled: bool) -> dict[str, Any]:
        """Save and apply the Wi-Fi power save setting; True is stock."""

        return normalize_wifi(
            await self._request_json("POST", "/api/v1/wifi", json_data={"power_save": enabled})
        )

    async def async_camera_picture(self, control: str | None, value: int | None) -> Any:
        return await self._request_json(
            "GET" if control is None else "POST", "/api/v1/video/picture",
            json_data=None if control is None else {"control": control, "value": value},
            request_timeout=8.0,
        )

    async def async_set_ringer_muted(self, muted: bool) -> dict[str, Any]:
        """Mute or unmute the device ringer."""

        data = await self._request_json(
            "POST",
            "/api/v1/ringer",
            json_data={"muted": muted},
            # Cover the GUI deadline, device readback and final event delivery.
            request_timeout=15.0,
        )
        return normalize_ringer(data)

    async def async_set_ringer_volume(self, volume: int) -> dict[str, Any]:
        """Set the device ringer volume."""

        data = await self._request_json(
            "POST",
            "/api/v1/ringer",
            json_data={"volume": int(volume)},
        )
        return normalize_ringer(data)

    async def async_configure_device_activations(
        self,
        *,
        enabled: bool,
        auto_discover: bool,
        items: Sequence[Mapping[str, Any]],
        stair_light_address: str,
    ) -> AuthConfigStatus:
        """Configure native-agent C300X activation discovery and the stair light's address.

        An empty address leaves the stair light at the station's own.
        """

        payload: dict[str, Any] = {
            "activationsEnabled": bool(enabled),
            "activationsAutoDiscover": bool(auto_discover),
            "activationItemsJson": activation_items_json(items),
            "stairLightDefaultAddress": normalize_stair_light_address(stair_light_address)
            if stair_light_address else "",
        }
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)
