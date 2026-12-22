"""The monitor's notification entity, the Smart Home panel's and send_alert."""

from __future__ import annotations

from typing import Any

from homeassistant.components.notify import NotifyEntity
from homeassistant.components.notify.const import NotifyEntityFeature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .capabilities import entry_device_ui_enabled
from .display_alerts import ALERT_DATA_SCHEMA, alert_options, async_send_display_alert
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import service_validation_error
from .model_names import entry_model
from .notify_speech import async_speak, prepare_speech
from .panel_options import wanted
from .schema_compat import vol
from .service_target import TARGET_FIELDS, resolve_service_target

PARALLEL_UPDATES = 1

SEND_ALERT_SCHEMA = ALERT_DATA_SCHEMA.extend({
    **TARGET_FIELDS,
    vol.Required("message"): str,
    vol.Optional("title"): str,
})


async def async_setup_entry(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the monitor, and the Smart Home panel where it exists."""
    entities: list[NotifyEntity] = [C300XNotifyEntity(entry)]
    if getattr(entry.runtime_data, "smart_home", None) is not None:
        entities.append(C300XPanelNotice(entry))
    async_add_entities(entities)


def panel_for_entry(entry: Any) -> Any:
    """The station's Smart Home panel, or a translated error without one."""
    panel = getattr(getattr(entry, "runtime_data", None), "smart_home", None)
    if panel is None or not wanted(entry):
        raise service_validation_error("panel_unavailable", entry=entry)
    return panel


async def _require_admin(entity: NotifyEntity) -> None:
    # HA sets the entity context immediately before calling us. Entity
    # control alone does not grant permission to wake a monitor.
    context = entity._context
    if context and context.user_id:
        user = await entity.hass.auth.async_get_user(context.user_id)
        if user is None:
            raise UnknownUser(context=context)
        if not user.is_admin:
            raise Unauthorized(context=context)


class C300XNotifyEntity(C300XEntity, NotifyEntity):
    """Standard HA notifications use the monitor's default effects."""

    _attr_supported_features = NotifyEntityFeature.TITLE
    _attr_translation_key = "monitor"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "monitor")
        self._runtime = entry.runtime_data

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        await _require_admin(self)
        if getattr(self._entry, "runtime_data", None) is not self._runtime:
            raise ServiceValidationError("C300X monitor is unloaded")
        await _send(self.hass, self._entry, message, title, {})


class C300XPanelNotice(C300XEntity, NotifyEntity):
    """A short line in the Smart Home panel, which opens it when closed."""

    _attr_translation_key = "panel_notice"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "panel_notice")

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        await _require_admin(self)
        await panel_for_entry(self._entry).notify(message, True)


async def async_send_alert(hass: HomeAssistant, call: ServiceCall) -> None:
    """Deliver a validated, admin-authorized alert to one station."""
    entry = resolve_service_target(hass, call).entry
    data = {key: value for key, value in call.data.items() if key in ALERT_DATA_SCHEMA.schema}
    await _send(hass, entry, call.data["message"], call.data.get("title"), data)


async def _send(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, message: str,
    title: str | None, data: dict[str, Any],
) -> None:
    if entry.state is not ConfigEntryState.LOADED or not entry_device_ui_enabled(entry):
        raise ServiceValidationError("C300X monitor is not enabled and loaded")
    if title == "" or not message.strip():
        raise ServiceValidationError("Notification title and message must not be empty")
    # HA cancels entry background tasks on unload. Await delivery so errors
    # still reach the caller and HA records only successful notifications.
    await entry.async_create_background_task(
        hass, _deliver(hass, entry, message, title or "Home Assistant", data), "C300X monitor alert",
    )


async def _deliver(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, message: str, title: str, data: dict[str, Any],
) -> None:
    options = alert_options(data, entry_model(entry))
    speech = None if not options["tts"] else prepare_speech(
        hass, entry, message, engine=options.get("tts_engine"), language=options.get("language"),
    )
    unconfirmed: HomeAssistantError | None = None
    if options["display"] or options["led"]:
        try:
            await async_send_display_alert(hass, entry, message, title=title, data=data)
        except ServiceValidationError:
            raise
        except HomeAssistantError as err:
            # The display may still have it; the spoken part is not lost with it.
            if speech is None:
                raise
            unconfirmed = err
    if speech is not None:
        await async_speak(hass, speech)
    if unconfirmed is not None:
        raise unconfirmed
