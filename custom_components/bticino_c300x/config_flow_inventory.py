"""The devices overview and its separate manual editors, shared by all entry flows."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import aiohttp_client, translation

from .api import C300XAgentApi, build_agent_base_url
from .config_flow_activations import (
    ACTIVATION_STEP_DONE,
    ACTIVATION_STEP_ITEM,
    activation_item_form,
    activation_item_limit,
    activation_item_step,
    activation_manage_step,
    activation_settings_step,
)
from .config_schemas import (
    device_activation_manage_schema,
    devices_schema,
    stair_light_schema,
)
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_LOCAL_DOOR_EVENTS_ONLY,
    CONF_LOCAL_LIGHT_EVENTS_ONLY,
    DEFAULT_AGENT_PORT,
    DEVICE_ACTIVATION_MODE_MANUAL,
    DOMAIN,
)
from .station_inventory import (
    StationInventory,
    async_read_inventory,
    inventory_placeholders,
)


async def async_inventory_page(
    hass: Any, connection: dict[str, Any]
) -> tuple[StationInventory, dict[str, str]]:
    snapshot = StationInventory()
    if connection.get(CONF_AGENT_HOST) and connection.get(CONF_AGENT_TOKEN):
        api = C300XAgentApi(
            aiohttp_client.async_get_clientsession(hass),
            build_agent_base_url(
                connection[CONF_AGENT_HOST],
                connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT),
            ),
            connection[CONF_AGENT_TOKEN],
        )
        snapshot = await async_read_inventory(api)
    prefix = f"component.{DOMAIN}.selector.inventory_text.options."
    texts = await translation.async_get_translations(
        hass, hass.config.language, "selector", {DOMAIN}
    )
    return snapshot, {
        key.removeprefix(prefix): value
        for key, value in texts.items()
        if key.startswith(prefix)
    }


class DevicesSteps:
    """Edit a flow-local draft. Inventory rows are never copied into that draft."""

    _devices_data: dict[str, Any]
    _devices_snapshot: StationInventory
    _devices_labels: dict[str, str]
    _devices_step: str
    _devices_edit_id: str | None

    async def _async_devices(
        self: Any,
        step_id: str,
        connection: dict[str, Any],
        data: dict[str, Any],
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult | None:
        self._devices_data = data
        self._devices_step = step_id
        for key in (CONF_LOCAL_DOOR_EVENTS_ONLY, CONF_LOCAL_LIGHT_EVENTS_ONLY):
            if user_input and key in user_input:
                data[key] = user_input[key] is True
        action = (user_input or {}).get("inventory_action", "done")
        if user_input is None or action == "refresh":
            self._devices_snapshot, self._devices_labels = await async_inventory_page(
                self.hass, connection
            )
        elif action == "manual":
            return cast(ConfigFlowResult, await self.async_step_manual_functions())
        elif action == "stair_light":
            return cast(ConfigFlowResult, await self.async_step_stair_light_settings())
        elif action == "done":
            return None
        return cast(ConfigFlowResult, self._devices_form())

    def _devices_form(self: Any) -> ConfigFlowResult:
        return cast(
            ConfigFlowResult,
            self.async_show_form(
                step_id=self._devices_step,
                data_schema=devices_schema(self._devices_data, overview=self._devices_step == "device_activations"),
                description_placeholders=inventory_placeholders(
                    self._devices_snapshot,
                    self._devices_data.get(CONF_DEVICE_ACTIVATIONS, []),
                    self._devices_labels,
                ),
            ),
        )

    async def async_step_manual_functions(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        data = self._devices_data
        result = activation_manage_step(
            user_input,
            data.get(CONF_DEVICE_ACTIVATIONS, []),
            max_items=activation_item_limit(data),
        )
        self._devices_edit_id = result.edit_id
        data[CONF_DEVICE_ACTIVATIONS] = result.items
        if result.next_step == ACTIVATION_STEP_DONE:
            if self._devices_step == "device_activations":
                return cast(ConfigFlowResult, await self.async_step_device_activations({"inventory_action": "done"}))
            return cast(ConfigFlowResult, self._devices_form())
        if result.next_step == ACTIVATION_STEP_ITEM:
            return cast(ConfigFlowResult, await self.async_step_manual_function())
        return cast(
            ConfigFlowResult,
            self.async_show_form(
                step_id="manual_functions",
                data_schema=device_activation_manage_schema(result.items),
                errors=result.errors,
            ),
        )

    async def async_step_manual_function(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        data = self._devices_data
        result = activation_item_step(
            user_input,
            data.get(CONF_DEVICE_ACTIVATIONS, []),
            self._devices_edit_id,
            data,
        )
        self._devices_edit_id = result.edit_id
        data[CONF_DEVICE_ACTIVATIONS] = result.items
        if result.next_step != ACTIVATION_STEP_ITEM:
            return cast(ConfigFlowResult, await self.async_step_manual_functions())
        return activation_item_form(
            self.async_show_form,
            step_id="manual_function",
            items=result.items,
            edit_id=result.edit_id,
            errors=result.errors,
        )

    async def async_step_stair_light_settings(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        data = self._devices_data
        updated, errors = activation_settings_step(user_input, data)
        manual = (
            updated.get(CONF_DEVICE_ACTIVATION_MODE) == DEVICE_ACTIVATION_MODE_MANUAL
        )
        new_address = (
            manual
            and data.get(CONF_DEVICE_ACTIVATION_MODE) != DEVICE_ACTIVATION_MODE_MANUAL
        )
        parts = (
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
        )
        show_parts = (
            new_address
            and user_input is not None
            and all(key not in user_input for key in parts)
        )
        if user_input is not None and manual and not show_parts:
            for key in parts:
                if not str(user_input.get(key) or "").strip():
                    errors[key] = "invalid_stair_light_part"
        if len(data.get(CONF_DEVICE_ACTIVATIONS, [])) > activation_item_limit(updated):
            errors["base"] = "invalid_device_activations"
        if not errors and user_input is not None and not show_parts:
            data.update(updated)
            finish = getattr(self, f"async_step_{self._devices_step}")
            return cast(ConfigFlowResult, await finish({"inventory_action": "done"}))
        return cast(
            ConfigFlowResult,
            self.async_show_form(
                step_id="stair_light_settings",
                data_schema=stair_light_schema(updated, new_address=new_address),
                errors=errors,
            ),
        )
