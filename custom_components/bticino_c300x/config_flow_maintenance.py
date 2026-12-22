"""Station settings and explicitly confirmed repair actions."""

from collections.abc import Mapping
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api_errors import (
    C300XAgentApiAuthError,
    C300XAgentApiError,
    C300XUnsupportedActiveRouteError,
)
from .config_flow_key_errors import async_rejected_key_errors
from .const import CONF_STATION_ID
from .entry_config import entry_config_value
from .maintenance_policy import maintenance_items
from .model_names import entry_model
from .schema_compat import vol
from .station_maintenance import (
    ACCESS_MODES,
    async_apply_setting,
    async_read_setting,
)

GROUPS = {
    "network": ("maintenance_mdns_discovery", "firewall_patch", "ipv6_firewall_patch"),
    "station_access": ("maintenance_ssh", "maintenance_no_auth"),
}


def _field(key: str, item: str) -> str:
    if key == "firewall":
        return item
    return "mode" if key == "maintenance_no_auth" else "enabled"


class MaintenanceSteps:
    """Bind confirmation to the selected action and the same running station."""

    _maintenance_target: tuple[str, Any, dict[str, bool | str | None]] | None = None

    def _maintenance_group(self: Any, group: str) -> ConfigFlowResult:
        self._maintenance_target = None
        available = maintenance_items(self._config_entry)
        items = [key for key in GROUPS[group] if key in available]
        if group == "network" and any(k.endswith("firewall_patch") for k in items):
            items = [k for k in items if not k.endswith("firewall_patch")] + ["firewall"]
        return cast(ConfigFlowResult, self.async_show_menu(
            step_id=group, menu_options=[*items, "system_maintenance"],
        ))

    async def async_step_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self._maintenance_group("network")

    async def async_step_station_access(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self._maintenance_group("station_access")

    def _maintenance_parent(self, key: str) -> ConfigFlowResult:
        return self._maintenance_group(next(group for group, keys in GROUPS.items() if key in keys))

    async def _maintenance_form(
        self: Any, key: str, user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        entry = self._config_entry
        available = maintenance_items(entry)
        keys = [k for k in GROUPS["network"] if k.endswith("firewall_patch") and k in available] if key == "firewall" else [key]
        if not keys or not set(keys).issubset(available):
            return cast(ConfigFlowResult, self.async_abort(reason="channel_unsupported"))
        api = entry.runtime_data.api
        target = self._maintenance_target
        self._maintenance_target = None
        action_only = key == "remove_agent"
        if user_input is not None:
            if action_only and user_input.get("confirm") is not True:
                return cast(ConfigFlowResult, await self.async_step_system_maintenance())
            if not target or target[0] != key or target[1] is not api:
                return cast(ConfigFlowResult, self.async_abort(reason="maintenance_failed"))
            if not action_only:
                if set(keys) != set(target[2]):
                    return cast(ConfigFlowResult, self.async_abort(reason="maintenance_failed"))
                for item in keys:
                    field_name = _field(key, item)
                    value = user_input.get(field_name)
                    if item == "maintenance_no_auth":
                        if not isinstance(value, str) or value not in ACCESS_MODES:
                            return cast(ConfigFlowResult, self.async_abort(reason="maintenance_failed"))
                    elif type(value) is not bool:
                        return cast(ConfigFlowResult, self.async_abort(reason="maintenance_failed"))
                    if value != target[2][item]:
                        self._station_settings[item] = (entry_config_value(entry, CONF_STATION_ID), value)
                return cast(ConfigFlowResult, self._maintenance_parent(keys[0]))

        errors: dict[str, str] = {}
        fields: dict[Any, Any] = {}
        placeholders = {"station": entry.title}
        shown: dict[str, bool | str | None] = {}
        try:
            status: Mapping[str, Any] = {}
            for item in keys:
                if item == "remove_agent":
                    continue
                current, status = await async_read_setting(entry, item)
                if key == "maintenance_ssh" and status.get("state") == "managed_externally":
                    return cast(ConfigFlowResult, self.async_abort(
                        reason="ssh_managed_externally",
                        description_placeholders={"manager": str(status.get("manager") or "?")},
                    ))
                if not action_only:
                    if item in self._station_settings:
                        current = self._station_settings[item][1]
                    shown[item] = current
                    name = _field(key, item)
                    field = vol.Required(name, default=current) if current is not None else vol.Required(name)
                    if item == "maintenance_no_auth":
                        fields[field] = SelectSelector(SelectSelectorConfig(
                            options=list(ACCESS_MODES), mode=SelectSelectorMode.LIST,
                            translation_key="station_access_mode",
                        ))
                    else:
                        fields[field] = bool
            if action_only:
                fields[vol.Required("confirm", default=False)] = bool
            if (getattr(getattr(entry, "runtime_data", None), "api", None) is not api
                    or self.hass.config_entries.async_get_entry(entry.entry_id) is not entry
                    or not set(keys).issubset(maintenance_items(entry))):
                return cast(ConfigFlowResult, self.async_abort(reason="maintenance_failed"))
            if user_input is not None:
                await async_apply_setting(self.hass, entry, key, True, status)
                return cast(ConfigFlowResult, self.async_abort(reason="removal_scheduled"))
        except C300XAgentApiAuthError as err:
            errors = await async_rejected_key_errors(self, api, err, "maintenance_failed")
        except C300XUnsupportedActiveRouteError as err:
            errors = {"base": "foreign_active_route" if err.refusal == "foreign_active_route" else "unsupported_active_route"}
        except C300XAgentApiError:
            errors = {"base": "maintenance_failed"}
        if errors:
            # Return to the menu without offering to repeat a possibly completed write.
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="maintenance_error", data_schema=vol.Schema({}), errors=errors,
                description_placeholders={"model": entry_model(entry)},
            ))
        self._maintenance_target = (key, api, shown)
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=key, data_schema=vol.Schema(fields), description_placeholders=placeholders,
        ))

    async def async_step_maintenance_error(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return cast(ConfigFlowResult, await self.async_step_system_maintenance())

    async def async_step_maintenance_ssh(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._maintenance_form("maintenance_ssh", user_input)

    async def async_step_maintenance_no_auth(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._maintenance_form("maintenance_no_auth", user_input)

    async def async_step_maintenance_mdns_discovery(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._maintenance_form("maintenance_mdns_discovery", user_input)

    async def async_step_firewall(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._maintenance_form("firewall", user_input)

    async def _finish_settings(self: Any) -> ConfigFlowResult | None:
        entry = self._config_entry
        for key, (station_id, enabled) in list(self._station_settings.items()):
            try:
                # A normal entry reload replaces the API, not the station.
                api = getattr(getattr(entry, "runtime_data", None), "api", None)
                if (api is None or self.hass.config_entries.async_get_entry(entry.entry_id) is not entry
                        or entry_config_value(entry, CONF_STATION_ID) != station_id or key not in maintenance_items(entry)):
                    raise C300XAgentApiError("Station changed")
                current, status = await async_read_setting(entry, key)
                if (getattr(getattr(entry, "runtime_data", None), "api", None) is not api
                        or self.hass.config_entries.async_get_entry(entry.entry_id) is not entry
                        or entry_config_value(entry, CONF_STATION_ID) != station_id
                        or key not in maintenance_items(entry)
                        or (key == "maintenance_ssh" and status.get("state") == "managed_externally")):
                    raise C300XAgentApiError("Station changed")
                if current != enabled:
                    await async_apply_setting(self.hass, entry, key, enabled, status)
            except C300XAgentApiError:
                return cast(ConfigFlowResult, self.async_show_form(
                    step_id="done", data_schema=vol.Schema({}), errors={"base": "maintenance_failed"},
                ))
            del self._station_settings[key]
        return None

    async def async_step_remove_agent(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._maintenance_form("remove_agent", user_input)
