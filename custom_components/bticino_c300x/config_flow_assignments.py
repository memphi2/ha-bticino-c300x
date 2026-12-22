"""Persist one entrance at a time; stale forms cannot move a button."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigEntryState, ConfigFlowResult
from homeassistant.helpers import selector

from .assignments import KINDS, LINKS, choices, links, lock_in_use
from .call_sync import entry_call_registry
from .config_flow_entry_update import async_ensure_entry_reload
from .identity import station_id, station_id_known
from .schema_compat import vol


def _select(labels: dict[str, str]) -> Any:
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=[selector.SelectOptionDict(value=key, label=value) for key, value in labels.items()],
        mode=selector.SelectSelectorMode.DROPDOWN,
        translation_key="entrance_assignment",
    ))


def _units(flow: Any) -> dict[str, str]:
    entry = flow._config_entry
    registry = entry_call_registry(entry)
    if (flow.hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or entry.state is not ConfigEntryState.LOADED or not station_id_known(entry)
            or not registry or not registry.loaded):
        return {}
    return {
        u.id: f"{u.name or u.id} ({u.where})" if (u.name or u.id) != u.where else u.where
        for u in registry.units.values()
    }


class AssignmentSteps:
    async def async_step_assign_entrance(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        units = _units(self)
        if not units:
            return cast(ConfigFlowResult, self.async_abort(reason="no_entrances"))
        entry = self._config_entry
        if user_input is None:
            self._assignment_owner = (station_id(entry), units)
            if len(units) == 1:
                user_input = {"entrance": next(iter(units))}
        if user_input is not None:
            unit = user_input["entrance"]
            if unit not in units or self._assignment_owner != (station_id(entry), units):
                return cast(ConfigFlowResult, self.async_abort(reason="assignments_changed"))
            self._assignment_unit = unit
            self._assignment_saved = links(entry)
            return cast(ConfigFlowResult, await self.async_step_assign_buttons())
        return cast(ConfigFlowResult, self.async_show_form(step_id="assign_entrance", data_schema=vol.Schema({
            vol.Required("entrance"): _select(units),
        })))

    async def async_step_assign_buttons(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry, unit = self._config_entry, self._assignment_unit
        units = _units(self)
        saved = links(entry)
        if (unit not in units or self._assignment_owner != (station_id(entry), units)
                or saved != self._assignment_saved or "*" in saved):
            return cast(ConfigFlowResult, self.async_abort(reason="assignments_changed"))
        pool = choices(self.hass, entry, unit)
        errors = {}
        if user_input is not None:
            if pool != self._assignment_pool or any(
                user_input[k] not in ("auto", "none") and user_input[k] not in pool[k] for k in KINDS
            ):
                return cast(ConfigFlowResult, self.async_abort(reason="assignments_changed"))
            lock = user_input["lock"]
            if lock in pool["lock"] and lock_in_use(saved, unit, lock):
                errors["lock"] = "lock_assigned"
            else:
                updated = dict(saved)
                updated.pop(unit, None)
                if pair := {k: user_input[k] for k in KINDS if user_input[k] != "auto"}:
                    updated[unit] = pair
                if updated != saved:
                    options = dict(entry.options)
                    if updated:
                        options[LINKS] = updated
                    else:
                        options.pop(LINKS, None)
                    listeners = bool(entry.update_listeners)
                    changed = self.hass.config_entries.async_update_entry(entry, options=options)
                    async_ensure_entry_reload(self.hass, entry, changed=changed, had_listeners=listeners)
                return cast(ConfigFlowResult, await self.async_step_devices())
        self._assignment_pool = pool
        fields = {}
        previous = user_input or saved.get(unit, {})
        for kind, targets in pool.items():
            labels = {"auto": "auto", "none": "none"}
            for ref, target in targets.items():
                state = self.hass.states.get(target["entity_id"])
                labels[ref] = f"{state.name} ({target['address']})"
            value = previous.get(kind, "auto") if isinstance(previous, dict) else "none"
            fields[vol.Required(kind, default=value if value in labels else "none")] = _select(labels)
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="assign_buttons", data_schema=vol.Schema(fields),
            description_placeholders={"address": units[unit]}, errors=errors,
        ))
