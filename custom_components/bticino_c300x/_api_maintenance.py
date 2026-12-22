"""Maintenance endpoints: ssh, reboot, firewall, qml, mqtt, agent update, display bridge."""

from __future__ import annotations

import asyncio
import zlib
from base64 import b64encode
from pathlib import Path
from typing import Any

from ._api_core import _RESTART_WRITE_TIMEOUT, _SETUP_TIMEOUT, _C300XApiCore
from ._api_normalize import (
    _ok_response,
    normalize_agent_diagnostics,
    normalize_auth_config_status,
    normalize_device_user_status,
    normalize_firewall_status,
    normalize_legacy_mqtt_status,
    normalize_mqtt_status,
    normalize_qml_patch_status,
    normalize_self_test,
    normalize_ssh_status,
)
from .agent_contracts import (
    AgentDiagnosticsStatus,
    AuthConfigStatus,
    FirewallStatus,
    SelfTestStatus,
)
from .api_errors import (
    C300XAgentApiAuthError,
    C300XAgentApiResponseError,
    SmartphoneRouteNotConfirmed,
)

_MAINTENANCE_JOB_TIMEOUT = 15.0
# SSH status gets 15 s, preceded by up to 60 s for a start/stop command.
_SSH_STATUS_TIMEOUT = 20.0
_SSH_CHANGE_TIMEOUT = 60.0 + _SSH_STATUS_TIMEOUT
# 30 s native deadline, 15 s for the script's rollback after SIGTERM, margin.
# The media-user label is set and restored by such a write, GUI restart included.
_QML_WRITE_JOB_TIMEOUT = 50.0
# 10 s native deadline, the same 15 s for the script to finish the restart, margin.
_GUI_RELOAD_JOB_TIMEOUT = 30.0
_UPDATE_REQUEST_TIMEOUT = 20.0
_WLAN_FILTER_DIR = Path(__file__).parent / "wlan_filter"
_WLAN_PROFILES = ("c300x-1.7.19", "c300x-2.0.2", "c100x-1.5.8")


def _wlan_module(profile: str) -> str:
    """Read and encode only a bundled module, off the HA event loop."""
    if profile not in _WLAN_PROFILES:
        raise C300XAgentApiResponseError("Unsupported WLAN filter profile")
    try:
        module = (_WLAN_FILTER_DIR / f"{profile}.ko").read_bytes()
    except OSError as err:
        raise C300XAgentApiResponseError("WLAN filter module unavailable") from err
    if not module:
        raise C300XAgentApiResponseError("Empty WLAN filter module")
    return b64encode(zlib.compress(module, 9)).decode("ascii")


class _ApiMaintenanceMixin(_C300XApiCore):
    """Maintenance endpoints: ssh, reboot, firewall, qml, mqtt, agent update, display bridge."""

    async def async_register_event_subscription(
        self,
        callback_url: str,
        token: str,
        events: list[str],
    ) -> dict[str, Any]:
        """Register the HA event webhook with the device agent."""

        data = await self._request_json(
            "POST",
            "/api/v1/events/subscriptions",
            json_data={
                "callback_url": callback_url,
                "token": token,
                "events": events,
            },
        )
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("event subscription returned non-object JSON")
        return data

    async def async_list_event_subscriptions(self) -> dict[str, Any]:
        """Return runtime event subscriptions from the device agent."""

        data = await self._request_json("GET", "/api/v1/events/subscriptions")
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError(
                "event subscriptions returned non-object JSON"
            )
        return data

    async def async_delete_event_subscription(self, subscription_id: str) -> None:
        """Delete a runtime event subscription from the device agent."""

        await self._request_json("DELETE", f"/api/v1/events/subscriptions/{subscription_id}")

    async def async_configure_display_bridge(
        self,
        *,
        enabled: bool,
        webhook_url: str = "",
        shared_secret: str = "",
    ) -> dict[str, Any]:
        """Configure the display bridge callback on the running device agent."""

        payload: dict[str, Any] = {"enabled": bool(enabled)}
        if enabled:
            payload["webhook_url"] = webhook_url
            payload["shared_secret"] = shared_secret
        data = await self._request_json(
            "POST",
            "/api/v1/display-bridge",
            json_data=payload,
        )
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("display bridge returned non-object JSON")
        return data

    async def async_display_bridge_status(self) -> dict[str, Any]:
        """Return display-bridge configuration status without mutating the agent."""

        data = await self._request_json("GET", "/api/v1/display-bridge")
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("display bridge status returned non-object JSON")
        return data

    async def async_notify_display_bridge_event(
        self, topic: str, *, unread: bool | None = None,
    ) -> dict[str, Any]:
        """Wake local display-bridge UI long-poll listeners for one topic."""

        data = await self._request_json(
            "POST",
            "/api/v1/display-bridge/events",
            json_data={"topic": str(topic), **({"unread": unread} if unread is not None else {})},
            request_timeout=2.0,
        )
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("display bridge event returned non-object JSON")
        return data

    async def async_diagnostics(self) -> AgentDiagnosticsStatus:
        """Return non-sensitive runtime diagnostics from the device agent."""

        data = await self._request_json("GET", "/api/v1/diagnostics")
        if not isinstance(data, dict):
            raise C300XAgentApiResponseError("diagnostics returned non-object JSON")
        return normalize_agent_diagnostics(data)

    async def async_self_test(self) -> SelfTestStatus:
        """Return the read-only device-agent architecture self-test."""

        data = await self._request_json(
            "GET",
            "/api/v1/self-test",
            request_timeout=_SETUP_TIMEOUT,
        )
        return normalize_self_test(data)

    async def async_device_user_status(self) -> dict[str, Any]:
        """Return non-sensitive Flexisip device-user status."""

        data = await self._request_json("GET", "/api/v1/device-user")
        return normalize_device_user_status(data)

    async def async_auth_config_status(self) -> AuthConfigStatus:
        """Return bootstrap/auth configuration status without exposing token values."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/auth",
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_validate_maintenance_auth(self) -> AuthConfigStatus:
        """Check admin access without letting a valid bearer mask a wrong key."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/auth",
            extra_headers={**self._maintenance_headers(), "Authorization": ""},
        )
        status = normalize_auth_config_status(data)
        # In API no-auth mode this GET is public. The native agent only exposes
        # the admin fingerprint to an authorized admin; do not mistake a public
        # status read for proof that the supplied maintenance key was accepted.
        if (
            status.get("no_auth")
            and not (
                status.get("maintenance_enabled")
                and status.get("maintenance_no_auth_allowed")
            )
            and not data.get("maintenance_token_fingerprint")
        ):
            raise C300XAgentApiAuthError(maintenance=True)
        return status

    async def async_set_no_auth_enabled(
        self,
        enabled: bool,
        *,
        api_token: str | None = None,
        maintenance_token: str | None = None,
        maintenance_no_auth_allowed: bool | None = None,
    ) -> AuthConfigStatus:
        """Enable or disable the agent bootstrap noAuth mode."""

        payload: dict[str, Any] = {"noAuth": enabled}
        if api_token:
            payload["apiToken"] = api_token
        if maintenance_token:
            payload["maintenanceToken"] = maintenance_token
        if maintenance_no_auth_allowed is not None:
            payload["maintenanceNoAuthAllowed"] = maintenance_no_auth_allowed
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_set_mdns_enabled(self, enabled: bool) -> AuthConfigStatus:
        """Enable or disable bootstrap mDNS discovery in the device agent."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data={"mdnsEnabled": bool(enabled)},
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_set_ipv6_firewall_enabled(self, enabled: bool) -> AuthConfigStatus:
        """Enable or disable the IPv6 firewall maintenance endpoint."""

        payload: dict[str, Any] = {"ipv6FirewallEnabled": bool(enabled)}
        if enabled:
            payload["maintenanceEnabled"] = True
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_set_firewall_enabled(self, enabled: bool) -> AuthConfigStatus:
        """Enable or disable the IPv4 firewall maintenance endpoint."""

        payload: dict[str, Any] = {"firewallEnabled": bool(enabled)}
        if enabled:
            payload["maintenanceEnabled"] = True
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_mqtt_status(self) -> dict[str, Any]:
        """Return native MQTT bridge status."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/mqtt",
            extra_headers=self._maintenance_headers(),
        )
        return normalize_mqtt_status(data)

    async def async_set_mqtt_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable the native MQTT bridge."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/mqtt",
            json_data={"enabled": bool(enabled)},
            extra_headers=self._maintenance_headers(),
        )
        return normalize_mqtt_status(data)

    async def async_migrate_legacy_mqtt_to_native(self) -> dict[str, Any]:
        """Disable legacy TcpDump2Mqtt and enable native MQTT when needed."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/mqtt/actions/migrate-legacy",
            json_data={"confirm": "migrate_legacy_mqtt"},
            extra_headers=self._maintenance_headers(),
        )
        return _ok_response(data)

    async def async_legacy_mqtt_status(self) -> dict[str, Any]:
        """Return legacy TcpDump2Mqtt autostart status."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/legacy-mqtt",
            extra_headers=self._maintenance_headers(),
        )
        return normalize_legacy_mqtt_status(data)

    async def async_set_legacy_mqtt_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or disable the legacy TcpDump2Mqtt autostart."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/legacy-mqtt",
            json_data={"enabled": bool(enabled)},
            extra_headers=self._maintenance_headers(),
        )
        return normalize_legacy_mqtt_status(data)

    async def async_prepare_agent_update(
        self,
        *,
        bundle_hash: str,
        agent_version: str,
    ) -> dict[str, Any]:
        """Prepare a staged native-agent self-update."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/update/prepare",
            json_data={
                "bundle_hash": bundle_hash,
                "agent_version": agent_version,
            },
            extra_headers=self._maintenance_headers(),
        )
        return _ok_response(data)

    async def async_upload_agent_update_chunk(
        self,
        *,
        path: str,
        sha256: str,
        mode: str,
        offset: int,
        data: bytes,
        final: bool,
    ) -> dict[str, Any]:
        """Upload one base64-encoded chunk for a staged agent update file."""

        response = await self._request_json(
            "POST",
            "/api/v1/maintenance/update/file",
            json_data={
                "path": path,
                "sha256": sha256,
                "mode": mode,
                "offset": offset,
                "data": b64encode(data).decode("ascii"),
                "final": final,
            },
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_UPDATE_REQUEST_TIMEOUT),
        )
        return _ok_response(response)

    async def async_apply_agent_update(self, *, bundle_hash: str) -> dict[str, Any]:
        """Apply a verified staged native-agent self-update."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/update/apply",
            json_data={"bundle_hash": bundle_hash, "confirm": "update_agent"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_UPDATE_REQUEST_TIMEOUT),
        )
        return _ok_response(data)

    async def async_normalize_agent_config(self) -> dict[str, Any]:
        """Rewrite the device config with the current agent schema and values."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/config/actions/normalize",
            json_data={"confirm": "normalize_config"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_UPDATE_REQUEST_TIMEOUT),
        )
        return _ok_response(data)

    async def async_ensure_homeassistant_user(
        self,
        *,
        account_label: str | None = None,
        smartphone_ring_ha: bool | None = None,
    ) -> dict[str, Any]:
        """Create or repair the dedicated Home Assistant Flexisip user."""

        payload: dict[str, Any] = {"confirm": "ensure_homeassistant_user"}
        if account_label:
            payload["account_label"] = account_label
        if smartphone_ring_ha is not None:
            if not isinstance(smartphone_ring_ha, bool):
                raise ValueError("smartphone_ring_ha must be a boolean")
            payload["smartphone_ring_ha"] = smartphone_ring_ha
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/device-user/actions/ensure-homeassistant",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_QML_WRITE_JOB_TIMEOUT),
        )
        status = normalize_device_user_status(data)
        if smartphone_ring_ha is not None and (
            status.get("smartphone_ring_ha_supported") is not True
            or status.get("smartphone_ring_ha") is not smartphone_ring_ha
        ):
            raise SmartphoneRouteNotConfirmed(status)
        return status

    async def async_restore_homeassistant_media_user_setup(self) -> dict[str, Any]:
        """Restore the device-side Home Assistant media user files from backups."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/device-user/actions/restore-homeassistant-setup",
            json_data={"confirm": "restore_ha_user_setup"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_QML_WRITE_JOB_TIMEOUT),
        )
        return normalize_device_user_status(data)

    async def async_set_maintenance_no_auth_allowed(
        self,
        enabled: bool,
    ) -> AuthConfigStatus:
        """Allow or deny noAuth access to maintenance endpoints."""

        payload: dict[str, Any] = {"maintenanceNoAuthAllowed": bool(enabled)}
        if enabled:
            payload["maintenanceEnabled"] = True
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)


    async def async_ssh_status(self) -> dict[str, Any]:
        """Return SSH service state through the maintenance API."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/ssh",
            request_timeout=self._job_timeout(_SSH_STATUS_TIMEOUT),
            extra_headers=self._maintenance_headers(),
        )
        return normalize_ssh_status(data)

    async def async_set_ssh_enabled(self, enabled: bool) -> dict[str, Any]:
        """Start or stop SSH through the maintenance API."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/ssh",
            request_timeout=self._job_timeout(_SSH_CHANGE_TIMEOUT),
            json_data={"enabled": enabled},
            extra_headers=self._maintenance_headers(),
        )
        return normalize_ssh_status(data)

    async def async_wlan_filter(self, enabled: bool | None = None, *, profile: str = "") -> dict[str, Any]:
        """Probe support or apply the matching filter without restarting the station."""
        payload: dict[str, Any] | None = None
        if enabled is not None:
            if not isinstance(enabled, bool) or profile not in _WLAN_PROFILES:
                raise C300XAgentApiResponseError("Invalid WLAN filter setting")
            payload = {"confirm": "set_wlan_filter", "enabled": enabled}
            if enabled:
                payload["module"] = await asyncio.to_thread(_wlan_module, profile)
        result = await self._request_json(
            "GET" if enabled is None else "POST", "/api/v1/maintenance/wlan-filter",
            json_data=payload, extra_headers=self._maintenance_headers(),
        )
        if (not isinstance(result, dict) or result.get("ok") is not True
                or not isinstance(result.get("supported"), bool)):
            raise C300XAgentApiResponseError("Invalid WLAN filter status")
        if enabled is None and result["supported"] is False:
            return result
        if (result["supported"] is not True or result.get("profile") not in _WLAN_PROFILES
                or not isinstance(result.get("enabled"), bool) or not isinstance(result.get("active"), bool)
                or (enabled is not None and (result["profile"] != profile or result["enabled"] is not enabled
                                             or result["active"] is not enabled))):
            raise C300XAgentApiResponseError("WLAN filter not confirmed")
        return result

    async def async_display_channel(self, enabled: bool | None = None) -> dict[str, Any]:
        """Read the device setting, or stage it for the next station boot."""

        payload = None if enabled is None else {"enabled": enabled, "confirm": "set_display_channel"}
        result = await self._request_json(
            "GET" if enabled is None else "POST", "/api/v1/maintenance/display-channel",
            json_data=payload, extra_headers=self._maintenance_headers(),
        )
        if not isinstance(result, dict) or result.get("ok") is not True or not all(
            isinstance(result.get(key), bool) for key in ("supported", "enabled", "changed")
        ):
            raise C300XAgentApiResponseError("Invalid display channel status")
        return result

    async def async_reboot(self, *, retry_patches: bool = False, only_if_idle: bool = False) -> dict[str, Any]:
        """Schedule a device reboot through the maintenance API.

        With ``retry_patches`` the station starts with its patches again after
        it had left them off. With ``only_if_idle`` the agent restarts only an
        idle station and answers `409 station_busy` (C300XStationBusyError)
        while a call or stream runs.
        """

        payload: dict[str, Any] = {"confirm": "reboot"}
        if retry_patches:
            payload["retry_patches"] = True
        if only_if_idle:
            payload["only_if_idle"] = True
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/reboot",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
            request_timeout=max(self._timeout, _RESTART_WRITE_TIMEOUT),
        )
        return _ok_response(data)

    async def async_c100x_display_status(self) -> dict[str, Any]:
        """Read the C100X display activation state; the agent answers from memory."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/c100x-display",
            extra_headers=self._maintenance_headers(),
        )
        if not isinstance(data, dict) or not isinstance(data.get("c100x_display"), dict):
            raise C300XAgentApiResponseError("Invalid C100X display status")
        return data

    async def async_c100x_display_activate(self) -> dict[str, Any]:
        """Start the C100X display pages; the agent reboots once the station is idle."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/c100x-display/actions/activate",
            json_data={"confirm": "activate_c100x_display"},
            extra_headers=self._maintenance_headers(),
        )
        return _ok_response(data)

    async def async_c100x_display_restore(self) -> dict[str, Any]:
        """Bring back the original C100X display, with one reboot once idle."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/c100x-display/actions/restore",
            json_data={"confirm": "restore_c100x_display"},
            extra_headers=self._maintenance_headers(),
        )
        return _ok_response(data)

    async def async_remove_agent(self) -> dict[str, Any]:
        """Schedule native agent removal while keeping SSH available."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/agent/actions/remove",
            json_data={"confirm": "remove_agent"},
            extra_headers=self._maintenance_headers(),
            request_timeout=max(self._timeout, _RESTART_WRITE_TIMEOUT),
        )
        return _ok_response(data)

    async def async_configure_callback_https(self, enabled: bool) -> AuthConfigStatus:
        """Persist the callback transport opt-in without initializing TLS live."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/auth",
            json_data={"httpsCallbacksEnabled": enabled},
            extra_headers=self._maintenance_headers(),
        )
        return normalize_auth_config_status(data)

    async def async_restart_agent(self, *, only_if_idle: bool = False) -> dict[str, Any]:
        """Restart the native device agent through the maintenance API."""

        payload: dict[str, Any] = {"confirm": "restart_agent"}
        if only_if_idle:
            payload["only_if_idle"] = True
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/agent/actions/restart",
            json_data=payload,
            extra_headers=self._maintenance_headers(),
        )
        return _ok_response(data)

    def _job_timeout(self, minimum: float = _MAINTENANCE_JOB_TIMEOUT) -> float:
        """Return the wait for a request the agent answers after running a script.

        Allow response overhead beyond the native job deadline: 10 s normally,
        or 30 s for QML writes plus the 15 s the agent then gives the script
        for its rollback before it answers ``qml_patch_timeout``. A GUI reload
        gets the same 15 s after its 10 s to finish the restart.
        Update requests also write to the device's flash and get longer.
        """

        return max(self._timeout, minimum)

    async def async_reload_gui(self, *, display_restart: bool = False) -> dict[str, Any]:
        """Reload the C300X graphical interface through the maintenance API.

        ``display_restart``: the station has the Qt 5 display of firmware
        3.0.x, whose restart first waits for the old display program to end
        (agent job limit 30 s there); the wait is then that of a display write.
        """

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/gui/actions/reload",
            json_data={"confirm": "reload_gui"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(
                _QML_WRITE_JOB_TIMEOUT if display_restart else _GUI_RELOAD_JOB_TIMEOUT
            ),
        )
        return _ok_response(data)

    async def async_firewall_status(self) -> FirewallStatus:
        """Return C300X persistent firewall rule state through the maintenance API."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/firewall",
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_apply_firewall(self) -> FirewallStatus:
        """Apply the persistent C300X API firewall rule."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/firewall/actions/apply",
            json_data={"confirm": "apply_firewall"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_restore_firewall(self) -> FirewallStatus:
        """Remove the persistent C300X API firewall rule."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/firewall/actions/restore",
            json_data={"confirm": "restore_firewall"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_ipv6_firewall_status(self) -> FirewallStatus:
        """Return C300X persistent IPv6 firewall rule state."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/ipv6-firewall",
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_apply_ipv6_firewall(self) -> FirewallStatus:
        """Apply the persistent C300X IPv6 API firewall rules."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/ipv6-firewall/actions/apply",
            json_data={"confirm": "apply_ipv6_firewall"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_restore_ipv6_firewall(self) -> FirewallStatus:
        """Remove the persistent C300X IPv6 API firewall rules."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/ipv6-firewall/actions/restore",
            json_data={"confirm": "restore_ipv6_firewall"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_firewall_status(data)

    async def async_qml_patch_status(self) -> dict[str, Any]:
        """Return device UI patch state through the maintenance API."""

        data = await self._request_json(
            "GET",
            "/api/v1/maintenance/qml-patch",
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(),
        )
        return normalize_qml_patch_status(data)

    async def async_apply_qml_patch(
        self,
        *,
        dynamic_homepage: bool | None = None,
        display_mode: str | None = None,
    ) -> dict[str, Any]:
        """Apply the device UI patch through the maintenance API.

        ``dynamic_homepage`` True installs the stock home page buttons, False
        the fixed pair side by side; None sends no layout, so the agent keeps
        the one on the device. Omitting display_mode independently preserves
        the installed mode.
        """

        json_data: dict[str, Any] = {"confirm": "apply_qml_patch"}
        if dynamic_homepage is not None:
            json_data["dynamic_homepage"] = dynamic_homepage
        if display_mode is not None:
            if display_mode not in ("qml", "app", "renderer"):
                raise ValueError("Invalid display mode")
            json_data["display_mode"] = display_mode
        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/qml-patch/actions/apply",
            json_data=json_data,
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_QML_WRITE_JOB_TIMEOUT),
        )
        return normalize_qml_patch_status(data)

    async def async_apply_qml_core_patch(self, *, suppress_star: bool | None = None) -> dict[str, Any]:
        """Apply the core media QML hook through the maintenance API."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/qml-patch/actions/apply-core",
            json_data={"confirm": "apply_qml_core_patch",
                       **({"suppress_star": suppress_star} if suppress_star is not None else {})},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_QML_WRITE_JOB_TIMEOUT),
        )
        return normalize_qml_patch_status(data)

    async def async_restore_qml_patch(self) -> dict[str, Any]:
        """Restore original device UI files through the maintenance API."""

        data = await self._request_json(
            "POST",
            "/api/v1/maintenance/qml-patch/actions/restore",
            json_data={"confirm": "restore_qml_patch"},
            extra_headers=self._maintenance_headers(),
            request_timeout=self._job_timeout(_QML_WRITE_JOB_TIMEOUT),
        )
        return normalize_qml_patch_status(data)
