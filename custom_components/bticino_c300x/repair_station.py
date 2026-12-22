"""User-confirmed station repairs with fresh state validation."""

from typing import Any

from homeassistant.core import HomeAssistant

from .api_errors import C300XAgentApiError, C300XUnsupportedActiveRouteError
from .maintenance_policy import pending_repair
from .repair_issues import async_delete_repair_issue
from .repair_work import ConfirmedRepairFlow
from .station_maintenance import async_apply_setting, async_read_setting


class StationRepair(ConfirmedRepairFlow):
    def __init__(self, hass: HomeAssistant, entry_id: str, action: str) -> None:
        super().__init__(hass, entry_id)
        self._action = action

    async def _confirm(self, user_input: dict[str, Any] | None) -> Any:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or not hasattr(entry, "runtime_data"):
            return self.async_abort(reason="entry_not_loaded")
        if user_input is None:
            return self.async_show_form(step_id="confirm")
        api = entry.runtime_data.api
        try:
            _, status = await async_read_setting(entry, self._action)
            if (self.hass.config_entries.async_get_entry(self._entry_id) is not entry
                    or getattr(getattr(entry, "runtime_data", None), "api", None) is not api):
                return self.async_abort(reason="entry_not_loaded")
            if pending_repair(entry, self._action, status):
                await async_apply_setting(self.hass, entry, self._action, True, status)
        except C300XUnsupportedActiveRouteError as err:
            return self.async_show_form(step_id="confirm", errors={"base": err.refusal})
        except C300XAgentApiError:
            return self.async_show_form(step_id="confirm", errors={"base": "maintenance_failed"})
        async_delete_repair_issue(self.hass, self._entry_id, self._action)
        return self.async_create_entry(data={})
