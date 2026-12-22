"""The station left its patches off: three starts in a row never got its display running.

The agent lays the display pages, the codec and the other patches over the
station's files at every start. When the display program does not stay up after
them, the station runs with its original files from the next start on and the
agent says so in its diagnostics. Home Assistant offers one more try.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant

from .api_errors import C300XAgentApiError
from .repair_issues import PATCHES_HELD_ISSUE, async_delete_repair_issue
from .repair_work import RepairStepWork, async_run_repair_step
from .schema_compat import vol


class PatchesHeldRepairFlow(RepairsFlow):
    """Ask, then let the station start with its patches again."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the repair flow."""

        self.hass = hass
        self._entry_id = entry_id
        self._work = RepairStepWork(hass, entry_id)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        """Start the repair flow."""

        return await self.async_step_confirm(None)

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> Any:
        """Restart the station with its patches after explicit confirmation."""

        return await async_run_repair_step(
            self, self._work, PATCHES_HELD_ISSUE, self._async_confirm, user_input
        )

    async def _async_confirm(self, user_input: dict[str, Any] | None) -> Any:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or not hasattr(entry, "runtime_data"):
            return self.async_abort(reason="entry_not_loaded")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await entry.runtime_data.api.async_reboot(retry_patches=True)
            except C300XAgentApiError:
                errors["base"] = "reboot_failed"
            else:
                diagnostics = entry.runtime_data.diagnostics
                if isinstance(diagnostics.agent_diagnostics, Mapping):
                    # Until the station is back: its next answer decides.
                    diagnostics.agent_diagnostics = {**diagnostics.agent_diagnostics, "patches_held": None}
                async_delete_repair_issue(self.hass, self._entry_id, PATCHES_HELD_ISSUE)
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"entry_title": str(getattr(entry, "title", "") or entry.entry_id)},
        )
