"""Lovelace card setup repair flow for BTicino C300X."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, cast

from homeassistant.components.lovelace.const import ConfigNotFound
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .card_inventory import (
    card_setup_handled,
    mark_card_setup_handled,
)
from .card_targets import CARD_TYPE, CardOffer, ExtraCard, card_offer
from .const import DOMAIN
from .entry_types import BticinoC300XConfigEntry
from .frontend import async_setup_frontend
from .identity import media_camera_unique_id, unit_unique_id
from .repair_issues import FRONTEND_CARD_SETUP_HINT_ISSUE, repair_issue_id
from .schema_compat import vol

_DOORBELL_CALL_CARD_TYPE = CARD_TYPE
_LOVELACE_DASHBOARD_FIELD = "dashboard_path"
_LOVELACE_DEFAULT_DASHBOARD_VALUE = "__default__"
_LOVELACE_VIEW_FIELD = "view_path"
_LOVELACE_C300X_VIEW_PATH = "c300x"
_LOVELACE_C300X_VIEW_TITLE = "C300X"


class FrontendCardSetupRepairFlow(RepairsFlow):
    """Repair flow that adds the bundled C300X Lovelace cards."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the repair flow."""

        self.hass = hass
        self._entry_id = entry_id
        self._offered: CardOffer | None = None

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> Any:
        """Start the repair flow."""

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_loaded")
        return self.async_show_menu(
            step_id="init",
            menu_options=("confirm", "ignore"),
            description_placeholders=_frontend_card_setup_placeholders(entry),
        )

    def _show_offer(self, entry: Any, offer: CardOffer, submitted: dict[str, Any]) -> Any:
        self._offered = offer
        return self.async_show_form(
            step_id="confirm",
            data_schema=_frontend_card_setup_schema(
                self.hass, has_units=bool(offer.keys), dashboard_path=_submitted_dashboard_path(submitted),
                view_path=_submitted_view_path(submitted), include_units=submitted.get("include_unit_cards", True),
            ),
            description_placeholders={**_frontend_card_setup_placeholders(entry), **offer.placeholders()},
        )

    async def async_step_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> Any:
        """Add the C300X cards to a storage Lovelace dashboard."""

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_loaded")
        offer = card_offer(self.hass, entry)
        if user_input is None or (self._offered is not None and self._offered != offer):
            return self._show_offer(entry, offer, user_input or {})
        self._offered = offer
        try:
            dashboard_path, view_path = _normalize_lovelace_target(
                user_input.get(_LOVELACE_DASHBOARD_FIELD),
                user_input.get(_LOVELACE_VIEW_FIELD),
            )
            await async_setup_frontend(self.hass)
            created_path = await _async_setup_lovelace_cards(
                self.hass,
                entry,
                dashboard_path=dashboard_path,
                view_path=view_path,
                units=offer.units if user_input.get("include_unit_cards", True) else (),
                extras=offer.extras if user_input.get("include_unit_cards", True) else (),
            )
        except _OfferChanged:
            if self.hass.config_entries.async_get_entry(self._entry_id) is not entry:
                return self.async_abort(reason="entry_not_loaded")
            return self._show_offer(entry, card_offer(self.hass, entry), user_input)
        except _LovelaceCardSetupError as err:
            return self.async_show_form(
                step_id="confirm",
                data_schema=_frontend_card_setup_schema(
                    self.hass,
                    dashboard_path=_submitted_dashboard_path(user_input),
                    view_path=_submitted_view_path(user_input),
                    has_units=bool(offer.keys),
                    include_units=user_input.get("include_unit_cards", True),
                ),
                errors={"base": err.error_key},
                description_placeholders={**_frontend_card_setup_placeholders(entry), **offer.placeholders()},
            )
        if self.hass.config_entries.async_get_entry(self._entry_id) is not entry:
            return self.async_abort(reason="entry_not_loaded")
        mark_card_setup_handled(self.hass, entry, offer.keys)
        current = card_offer(self.hass, entry)
        if not card_setup_handled(entry, current.keys):
            return self._show_offer(entry, current, user_input)
        ir.async_delete_issue(
            hass=self.hass,
            domain=DOMAIN,
            issue_id=repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, self._entry_id),
        )
        return self.async_create_entry(data={"dashboard_path": created_path})

    async def async_step_ignore(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> Any:
        """Persistently ignore the Lovelace card setup hint."""

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_loaded")
        mark_card_setup_handled(self.hass, entry, card_offer(self.hass, entry).keys)
        issue_id = repair_issue_id(
            FRONTEND_CARD_SETUP_HINT_ISSUE,
            self._entry_id,
        )
        ir.async_delete_issue(hass=self.hass, domain=DOMAIN, issue_id=issue_id)
        return self.async_create_entry(data={"ignored": True})


class _LovelaceCardSetupError(Exception):
    """Raised when Lovelace cards cannot be added automatically."""

    def __init__(self, error_key: str) -> None:
        super().__init__(error_key)
        self.error_key = error_key


class _OfferChanged(Exception):
    """A selected entity changed during dashboard loading."""


async def _async_setup_lovelace_cards(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *,
    dashboard_path: str | None = None,
    view_path: str = _LOVELACE_C300X_VIEW_PATH,
    units: tuple[str, ...] | None = None,
    extras: tuple[ExtraCard, ...] | None = None,
) -> str:
    """Add the C300X call cards to a storage Lovelace dashboard."""

    camera_entity_id = _resolve_doorbell_camera_entity_id(hass, entry)
    station_key = media_camera_unique_id(entry)
    offer = card_offer(hass, entry)
    selected_units = offer.units if units is None else units
    selected = offer.extras if extras is None else extras
    if camera_entity_id is None and not selected:
        raise _LovelaceCardSetupError("camera_entity_missing")

    dashboard_path, dashboard = _storage_lovelace_dashboard(hass, dashboard_path)
    try:
        config = await dashboard.async_load(False)
    except ConfigNotFound:
        config = {"views": []}
    except Exception as err:
        raise _LovelaceCardSetupError("lovelace_config_invalid") from err
    if not isinstance(config, dict):
        raise _LovelaceCardSetupError("lovelace_config_invalid")
    # Storage I/O can yield to entry removal, camera rename/reuse or a new
    # unit inventory. Check ownership before mutating even the in-memory config.
    if (hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or media_camera_unique_id(entry) != station_key
            or _resolve_doorbell_camera_entity_id(hass, entry) != camera_entity_id):
        raise _OfferChanged
    current = card_offer(hass, entry)
    latest = {x.key: x for x in current.extras}
    if not set(selected_units).issubset(current.units) or any(latest.get(t.key) != t for t in selected):
        raise _OfferChanged
    views = config.setdefault("views", [])
    if not isinstance(views, list):
        raise _LovelaceCardSetupError("lovelace_config_invalid")

    config_changed = False
    view = _c300x_view(views, view_path)
    if view is None:
        view = _empty_placeholder_view(views)
        if view is None:
            view = _new_c300x_view(view_path)
            views.append(view)
        else:
            view.clear()
            view.update(_new_c300x_view(view_path))
        config_changed = True
    else:
        config_changed = _remove_empty_placeholder_views(views, keep=view)

    for target in selected:
        if target.replaces and _missing_extra_cards(config, (target,), entry.entry_id):
            for old in _iter_lovelace_cards(config):
                if old == target.replaces:
                    # Only this exact, uncustomized diagnostic template can be
                    # upgraded in place. A user's card always stays as authored.
                    old.clear()
                    old.update(target.card)
                    config_changed = True
                    break
    missing = (_missing_cards(hass, entry, config, camera_entity_id, selected_units)
               if camera_entity_id else [])
    missing.extend(_missing_extra_cards(config, selected, entry.entry_id))
    if missing:
        _cards_for_view(view).extend(missing)
    if config_changed or missing:
        await dashboard.async_save(config)
    return _lovelace_dashboard_path(dashboard_path, view_path)


def _storage_lovelace_dashboard(
    hass: HomeAssistant,
    requested_path: str | None = None,
) -> tuple[str | None, Any]:
    """Return the preferred storage Lovelace dashboard."""

    dashboards, storage_mode = _storage_lovelace_dashboards(hass)
    paths = _visible_dashboard_paths(dashboards)
    if requested_path in (_LOVELACE_DEFAULT_DASHBOARD_VALUE, "lovelace"):
        paths = paths[:1]
    elif requested_path is not None:
        paths = (requested_path,)
    for path in paths:
        dashboard = dashboards.get(path)
        if (
            getattr(dashboard, "mode", None) == storage_mode
            and hasattr(dashboard, "async_load")
            and hasattr(dashboard, "async_save")
        ):
            return path, dashboard
    raise _LovelaceCardSetupError("lovelace_storage_unavailable")


def _visible_dashboard_paths(dashboards: dict[Any, Any]) -> tuple[str | None, ...]:
    """Match the Overview store selected by HA's Lovelace WebSocket API."""

    overview = "lovelace" if "lovelace" in dashboards else None
    return (overview, *sorted(path for path in dashboards if path not in (None, overview)))


def _storage_lovelace_dashboards(hass: HomeAssistant) -> tuple[dict[Any, Any], Any]:
    """Return Lovelace dashboards and the storage mode sentinel."""

    try:
        from homeassistant.components.lovelace.const import (  # noqa: PLC0415
            LOVELACE_DATA,
            MODE_STORAGE,
        )
    except (ImportError, ModuleNotFoundError) as err:
        raise _LovelaceCardSetupError("lovelace_unavailable") from err
    lovelace_data = hass.data.get(LOVELACE_DATA) if hasattr(hass, "data") else None
    dashboards = getattr(lovelace_data, "dashboards", None)
    if not isinstance(dashboards, dict):
        raise _LovelaceCardSetupError("lovelace_unavailable")
    return dashboards, MODE_STORAGE


def _resolve_doorbell_camera_entity_id(hass: HomeAssistant, entry: Any) -> str | None:
    """Resolve the doorbell camera entity for a config entry."""

    return _resolve_registry_entity_id(
        hass,
        entry,
        "camera",
        media_camera_unique_id(entry),
    )


def _resolve_registry_entity_id(
    hass: HomeAssistant,
    entry: Any,
    domain: str,
    unique_id: str | None,
) -> str | None:
    """Resolve a registered entity id for one C300X unique id."""

    if unique_id is None:
        return None
    try:
        from homeassistant.helpers import entity_registry as er  # noqa: PLC0415
    except (ImportError, ModuleNotFoundError):
        return None
    registry = er.async_get(hass)
    if registry is None or not hasattr(registry, "async_get_entity_id"):
        return None
    entity_id = registry.async_get_entity_id(
        domain,
        DOMAIN,
        unique_id,
    )
    if not isinstance(entity_id, str):
        return None
    row = registry.async_get(entity_id)
    return entity_id if row and row.config_entry_id == entry.entry_id and not row.disabled_by and not row.hidden_by else None


def _c300x_view(views: list[Any], view_path: str) -> dict[str, Any] | None:
    """Return the existing C300X Lovelace view."""

    for view in views:
        if not isinstance(view, dict):
            continue
        if (
            view.get("path") == view_path
            or (
                view_path == _LOVELACE_C300X_VIEW_PATH
                and view.get("title") == _LOVELACE_C300X_VIEW_TITLE
            )
        ):
            return view
    return None


def _new_c300x_view(view_path: str) -> dict[str, Any]:
    """Return a Home Assistant sections view for C300X cards."""

    return {
        "type": "sections",
        "title": _LOVELACE_C300X_VIEW_TITLE,
        "path": view_path,
        "sections": [{"type": "grid", "cards": []}],
    }


def _empty_placeholder_view(views: list[Any]) -> dict[str, Any] | None:
    """Return the first empty HA-created placeholder view."""

    for view in views:
        if isinstance(view, dict) and _is_empty_placeholder_view(view):
            return view
    return None


def _remove_empty_placeholder_views(
    views: list[Any],
    *,
    keep: dict[str, Any],
) -> bool:
    """Remove HA-created placeholder views before an existing C300X view."""

    original_len = len(views)
    views[:] = [
        view
        for view in views
        if view is keep
        or not (isinstance(view, dict) and _is_empty_placeholder_view(view))
    ]
    return len(views) != original_len


def _is_empty_placeholder_view(view: dict[str, Any]) -> bool:
    """Return true for HA's empty default sections view."""

    if view.get("path") or view.get("title"):
        return False
    sections = view.get("sections")
    if not isinstance(sections, list):
        return False
    if not sections:
        return True
    for section in sections:
        if not isinstance(section, dict):
            return False
        cards = section.get("cards")
        if not isinstance(cards, list):
            return False
        for card in cards:
            if not isinstance(card, dict):
                return False
            if card.get("type") != "heading":
                return False
            heading = str(card.get("heading") or "").strip().lower()
            if heading not in {"", "new section"}:
                return False
    return True


def _cards_for_view(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the card list where generated cards should be added."""

    if view.get("type") == "sections":
        sections = view.setdefault("sections", [])
        if not isinstance(sections, list):
            raise _LovelaceCardSetupError("lovelace_config_invalid")
        if not sections:
            sections.append({"type": "grid", "cards": []})
        section = sections[0]
        if not isinstance(section, dict):
            raise _LovelaceCardSetupError("lovelace_config_invalid")
        cards = section.setdefault("cards", [])
    else:
        cards = view.setdefault("cards", [])
    if isinstance(cards, list):
        return cards
    raise _LovelaceCardSetupError("lovelace_config_invalid")


# The card types of one outdoor unit; audio_unit is a unit without a camera.
_UNIT_CARD_TYPES = ("outdoor_unit", "audio_unit")


def _missing_cards(
    hass: HomeAssistant, entry: Any, config: dict[str, Any], camera: str, units: tuple[str, ...],
) -> list[dict[str, Any]]:
    camera_by_unit = {
        unit: entity for unit in units
        if (entity := _resolve_registry_entity_id(hass, entry, "camera", unit_unique_id(entry, unit, "camera")))
    }
    unit_cameras = {entity: unit for unit, entity in camera_by_unit.items()}
    covered: set[str | None] = set()
    for card in _iter_lovelace_cards(config):
        if card.get("type") != _DOORBELL_CALL_CARD_TYPE or card.get("source_id") is not None:
            continue
        role = card.get("card_type")
        if role not in (None, "station", *_UNIT_CARD_TYPES):
            continue
        owner = card.get("entry_id")
        if owner and owner != getattr(entry, "entry_id", None):
            continue
        entity = card.get("entity")
        pin = card.get("unit_id")
        if not entity and not owner:
            if pin is not None:
                continue
            entries = hass.config_entries.async_entries(DOMAIN)
            if len(entries) != 1 or entries[0].entry_id != entry.entry_id:
                continue
        if entity == camera or not entity:
            if ((isinstance(pin, str) and role != "station") or (
                pin is None and role not in _UNIT_CARD_TYPES and (card.get("mode") or "auto") in ("auto", "doorbell_call", "home_call")
            )):
                covered.add(pin)
        elif role != "station" and isinstance(entity, str) and entity in unit_cameras and pin in (None, unit_cameras[entity]):
            covered.add(unit_cameras[entity])
    base = _doorstation_card(camera, entry.entry_id)
    return ([] if None in covered else [base]) + [
        {**base, "card_type": "outdoor_unit", "entity": camera_by_unit.get(unit, camera), "unit_id": unit}
        for unit in units if unit not in covered
    ]


def _card_entities(card: dict[str, Any]) -> set[str]:
    refs = [card.get("entity")]
    if isinstance(rows := card.get("entities"), list):
        refs.extend(row.get("entity") if isinstance(row, dict) else row for row in rows)
    return {value for value in refs if isinstance(value, str)}


def _missing_extra_cards(
    config: dict[str, Any], targets: tuple[ExtraCard, ...], entry_id: str,
) -> list[dict[str, Any]]:
    cards = tuple(_iter_lovelace_cards(config))

    def covered(target: ExtraCard) -> bool:
        refs = _card_entities(target.card)
        for card in cards:
            owner = card.get("entry_id")
            if owner is not None and owner != entry_id:
                continue
            role = card.get("card_type")
            if card.get("type") == CARD_TYPE:
                if card.get("device_id") is not None and card["device_id"] != target.device_id:
                    continue
                if role not in (None, target.card.get("card_type")) or card.get("unit_id") or card.get("source_id"):
                    continue
                if (role == "camera" and owner == entry_id and isinstance(card.get("entity"), str)
                        and card["entity"] in (target.diagnostic, target.former_camera)):
                    return True
                if isinstance((anchor := card.get("entity")), str) and anchor in refs:
                    return True
                continue
            if refs & _card_entities(card):
                return True
        return False

    return [target.card for target in targets if not covered(target)]


def _iter_lovelace_cards(value: Any) -> Iterator[dict[str, Any]]:
    """Yield cards from a Lovelace config tree."""

    if isinstance(value, dict):
        if "type" in value:
            yield value
        for key in ("views", "sections", "cards", "card", "entities"):
            yield from _iter_lovelace_cards(value.get(key))
        return
    if isinstance(value, list):
        for item in value:
            yield from _iter_lovelace_cards(item)


def _doorstation_card(
    camera_entity_id: str,
    entry_id: str,
) -> dict[str, Any]:
    """Return the generated central doorstation Lovelace card config."""

    return {
        "type": _DOORBELL_CALL_CARD_TYPE,
        "card_type": "station",
        "entry_id": entry_id,
        "entity": camera_entity_id,
        "mode": "auto",
        "grid_options": {"columns": 12},
    }


def _lovelace_dashboard_path(
    path: str | None,
    view_path: str = _LOVELACE_C300X_VIEW_PATH,
) -> str:
    """Return the frontend path to the created C300X view."""

    dashboard_path = "lovelace" if path is None else path
    return f"/{dashboard_path}/{view_path}"


def _frontend_card_setup_schema(
    hass: HomeAssistant,
    *,
    dashboard_path: str | None = None,
    view_path: str = _LOVELACE_C300X_VIEW_PATH,
    has_units: bool = False,
    include_units: bool = True,
) -> vol.Schema:
    """Return the Lovelace card setup repair form schema."""

    dashboard_default = _dashboard_selector_value(dashboard_path)
    options = _dashboard_select_options(hass)
    if not any(option["value"] == dashboard_default for option in options):
        dashboard_default = options[0]["value"]
    view_default = view_path or _LOVELACE_C300X_VIEW_PATH
    return vol.Schema(
        {
            vol.Required(
                _LOVELACE_DASHBOARD_FIELD,
                default=dashboard_default,
            ): _dashboard_selector(hass),
            vol.Required(
                _LOVELACE_VIEW_FIELD,
                default=view_default,
            ): _text_selector(),
            **({vol.Optional("include_unit_cards", default=include_units): bool} if has_units else {}),
        }
    )


def _dashboard_selector(hass: HomeAssistant) -> Any:
    """Return a dashboard selector, falling back to plain text in tests."""

    try:
        from homeassistant.helpers import selector  # noqa: PLC0415
    except (ImportError, ModuleNotFoundError):
        return str
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=cast(Any, _dashboard_select_options(hass)),
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _text_selector() -> Any:
    """Return a text selector, falling back to plain text in tests."""

    try:
        from homeassistant.helpers import selector  # noqa: PLC0415
    except (ImportError, ModuleNotFoundError):
        return str
    return selector.TextSelector(selector.TextSelectorConfig())


def _dashboard_select_options(hass: HomeAssistant) -> list[dict[str, str]]:
    """Return storage-mode dashboard options for the repair form."""

    try:
        dashboards, storage_mode = _storage_lovelace_dashboards(hass)
    except _LovelaceCardSetupError:
        return [
            {
                "value": _LOVELACE_DEFAULT_DASHBOARD_VALUE,
                "label": "Lovelace (/lovelace)",
            }
        ]
    options: list[dict[str, str]] = []
    for path in _visible_dashboard_paths(dashboards):
        dashboard = dashboards.get(path)
        if getattr(dashboard, "mode", None) != storage_mode:
            continue
        config = getattr(dashboard, "config", None)
        label = (
            config.get("title")
            if isinstance(config, dict) and isinstance(config.get("title"), str)
            else None
        ) or (
            "Lovelace" if path is None else str(path)
        )
        options.append(
            {
                "value": _dashboard_selector_value(path),
                "label": f"{label} ({_lovelace_dashboard_path(path, '').rstrip('/')})",
            }
        )
    return options or [
        {
            "value": _LOVELACE_DEFAULT_DASHBOARD_VALUE,
            "label": "Lovelace (/lovelace)",
        }
    ]


def _dashboard_selector_value(path: str | None) -> str:
    """Return the repair-form value for a Lovelace dashboard path."""

    return _LOVELACE_DEFAULT_DASHBOARD_VALUE if path is None else path


def _normalize_lovelace_target(
    dashboard_path: Any,
    view_path: Any,
) -> tuple[str | None, str]:
    """Normalize dashboard and view input from the repair flow."""

    # Keep the explicit default selector distinct from an unspecified dashboard.
    dashboard = str(dashboard_path or "").strip().strip("/") or None
    view = str(view_path or _LOVELACE_C300X_VIEW_PATH).strip()
    if view.startswith("/"):
        parts = [part for part in view.strip("/").split("/") if part]
        if len(parts) >= 2:
            dashboard = _LOVELACE_DEFAULT_DASHBOARD_VALUE if parts[0] == "lovelace" else parts[0]
            view = parts[1]
        elif parts:
            view = parts[0]
    view = view.strip("/")
    if not view or "/" in view:
        raise _LovelaceCardSetupError("lovelace_config_invalid")
    return dashboard, view


def _submitted_dashboard_path(user_input: dict[str, Any]) -> str | None:
    """Return the submitted dashboard path for form defaults."""

    try:
        dashboard, _view = _normalize_lovelace_target(
            user_input.get(_LOVELACE_DASHBOARD_FIELD),
            None,
        )
    except _LovelaceCardSetupError:
        return None
    return dashboard


def _submitted_view_path(user_input: dict[str, Any]) -> str:
    """Return the submitted view path for form defaults."""

    value = str(user_input.get(_LOVELACE_VIEW_FIELD) or "").strip().strip("/")
    return value or _LOVELACE_C300X_VIEW_PATH


def _frontend_card_setup_placeholders(entry: Any) -> dict[str, str]:
    """Return Lovelace card setup repair description placeholders."""

    return {
        "dashboard_path": _lovelace_dashboard_path(None),
        "entry_title": str(getattr(entry, "title", "") or entry.entry_id),
    }
