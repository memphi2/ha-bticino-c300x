"""Frontend repair preserves stored dashboards and their view layouts."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import repair_flows_frontend as frontend
from custom_components.bticino_c300x.card_inventory import (
    additional_units,
    card_setup_handled,
    mark_card_setup_handled,
)
from custom_components.bticino_c300x.const import (
    CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION,
    FRONTEND_CARD_SETUP_REPAIR_VERSION,
)


@pytest.mark.parametrize(("language", "ring", "cards"), [
    ("en", "ring once at each entrance", "cards"),
    ("de", "einmal an jedem eingang", "karten"),
    ("es", "llama una vez desde cada entrada", "tarjetas"),
    ("fr", "sonnez une fois à chaque entrée", "cartes"),
    ("it", "suona una volta a ogni ingresso", "schede"),
])
def test_check_entrances_before_card_setup(language, ring, cards):
    root = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
    paths = [root / "translations" / f"{language}.json"]
    if language == "en":
        paths.append(root / "strings.json")
    for path in paths:
        texts = json.loads(path.read_text(encoding="utf-8"))
        options = texts["options"]["step"]
        issue = texts["issues"]["frontend_card_setup_hint"]
        repair = issue["fix_flow"]["step"]
        # Fixable issues explain the discovery prompt in the first flow step.
        assert cards in repair["init"]["description"].casefold()
        for step in (options["init"], options["init_c100x"], repair["init"], repair["confirm"]):
            description = step["description"].casefold()
            assert ring in description and cards in description, (path, step["title"])
        assert "{additional_units}" in repair["confirm"]["description"]


def _multi_entry():
    return SimpleNamespace(entry_id="entry", options={}, data={
        CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: FRONTEND_CARD_SETUP_REPAIR_VERSION,
        "station_id": "c300x-123456abcdef",
        "outdoor_units": {"default_unit": "0_2", "units": [
            {"id": "1", "where": "1"}, {"id": "0_2", "where": "0#2"}, {"id": "2", "where": "2"},
        ]},
    })


def test_handled_single_station_repair_offered_again_for_multiple_units():
    entry = _multi_entry()
    assert not card_setup_handled(entry)
    entry.data["outdoor_units"]["units"] = [{"id": "0_2", "where": "0#2"}]
    assert card_setup_handled(entry)


def test_repair_marks_only_units_offered_before_dashboard_save():
    entry = _multi_entry()
    captured = additional_units(entry)
    entry.data["outdoor_units"]["units"].append({"id": "3", "where": "3"})
    hass = SimpleNamespace(config_entries=Mock())
    mark_card_setup_handled(hass, entry, captured)
    entry.data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert not card_setup_handled(entry)
    entry.data["outdoor_units"]["units"].pop()
    entry.data["outdoor_units"]["units"].reverse()
    assert card_setup_handled(entry)


def test_an_entrance_first_seen_while_confirm_is_open_needs_confirmation(monkeypatch):
    entry = _multi_entry()
    units = entry.data["outdoor_units"]["units"]
    units[:] = [unit for unit in units if unit["id"] == "0_2"]
    hass = SimpleNamespace(data={}, config_entries=SimpleNamespace(async_get_entry=lambda _: entry))
    flow = frontend.FrontendCardSetupRepairFlow(hass, entry.entry_id)
    monkeypatch.setattr(flow, "async_show_form", lambda **kwargs: kwargs)
    monkeypatch.setattr(flow, "async_create_entry", lambda **kwargs: kwargs)
    save = AsyncMock(return_value="/lovelace/doors")
    monkeypatch.setattr(frontend, "_async_setup_lovelace_cards", save)
    monkeypatch.setattr(frontend, "async_setup_frontend", AsyncMock())
    monkeypatch.setattr(frontend, "mark_card_setup_handled", Mock())
    monkeypatch.setattr(frontend, "card_setup_handled", lambda *_: True)
    monkeypatch.setattr(frontend.ir, "async_delete_issue", Mock())
    assert asyncio.run(flow.async_step_confirm())["description_placeholders"]["additional_units"] == "0"
    units.append({"id": "21", "where": "21"})
    updated = asyncio.run(flow.async_step_confirm({"view_path": "doors"}))
    save.assert_not_awaited()
    assert updated["description_placeholders"]["additional_units"] == "1"
    assert updated["data_schema"]({})["view_path"] == "doors"
    asyncio.run(flow.async_step_confirm({"view_path": "doors", "include_unit_cards": False}))
    assert save.await_args.kwargs["units"] == ()


def test_repair_keeps_hint_if_another_unit_arrives_during_save(monkeypatch):
    entry = _multi_entry()

    def update_entry(current, *, data):
        current.data = data

    hass = SimpleNamespace(data={}, config_entries=SimpleNamespace(
        async_get_entry=lambda _: entry, async_update_entry=update_entry,
    ))
    flow = frontend.FrontendCardSetupRepairFlow(hass, entry.entry_id)
    monkeypatch.setattr(flow, "async_create_entry", lambda **kwargs: kwargs)
    monkeypatch.setattr(flow, "async_show_form", lambda **kwargs: kwargs)
    monkeypatch.setattr(frontend, "async_setup_frontend", AsyncMock())
    delete_issue = Mock()
    monkeypatch.setattr(frontend.ir, "async_delete_issue", delete_issue)

    async def save_cards(*_, units, **kwargs):
        assert units == ("1", "2")
        entry.data["outdoor_units"]["units"].append({"id": "3", "where": "3"})
        return "/lovelace/c300x"

    monkeypatch.setattr(frontend, "_async_setup_lovelace_cards", save_cards)
    result = asyncio.run(flow.async_step_confirm({"view_path": "doors"}))
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["additional_units"] == "3"
    assert result["data_schema"]({})["view_path"] == "doors"
    assert not card_setup_handled(entry)
    delete_issue.assert_not_called()


@pytest.mark.parametrize("stations", [1, 2])
def test_implicit_station_card_only_counts_if_unambiguous(dashboard, monkeypatch, stations):
    entry = _multi_entry()
    dashboard.hass.config_entries = SimpleNamespace(async_entries=lambda _: [entry] * stations)
    monkeypatch.setattr(frontend, "_resolve_registry_entity_id", lambda *_: None)
    base = frontend._doorstation_card("camera.door", entry.entry_id)
    implicit = {"type": base["type"]}
    cards = [{"type": "conditional", "card": implicit}, {"type": base["type"], "entity": "camera.door", "unit_id": "2"}]
    missing = frontend._missing_cards(dashboard.hass, entry, {"cards": cards}, "camera.door", ("1", "2"))
    assert [c.get("unit_id") for c in missing] == (["1"] if stations == 1 else [None, "1"])


def test_repair_preserves_custom_split_and_only_matches_working_pins(dashboard, monkeypatch):
    entry = dashboard.hass.entry = _multi_entry()
    base = frontend._doorstation_card("camera.door", entry.entry_id)
    custom = {**base, "mode": "home_call", "name": "Kitchen", "stair_light_entity": "button.stairs"}
    cards = [custom, {"type": base["type"], "unit_id": "1"},
             {"type": base["type"], "entity": "camera.door", "unit_id": "2", "mode": "doorbell_call"}]
    config = {"views": [{"path": "home", "cards": cards}]}
    dashboard._store.async_load.return_value = {"config": config}
    monkeypatch.setattr(frontend, "_resolve_registry_entity_id", lambda *_: None)
    asyncio.run(frontend._async_setup_lovelace_cards(dashboard.hass, entry, view_path="home"))
    assert cards[0] == custom
    assert cards[3:] == [{**base, "card_type": "outdoor_unit", "unit_id": "1"}]


def test_only_multi_station_form_offers_optional_unit_cards(dashboard, monkeypatch):
    monkeypatch.setattr(frontend, "_dashboard_selector", lambda _: str)
    monkeypatch.setattr(frontend, "_text_selector", lambda: str)
    assert "include_unit_cards" not in frontend._frontend_card_setup_schema(dashboard.hass)({})
    multi = frontend._frontend_card_setup_schema(dashboard.hass, has_units=True)
    assert multi({})["include_unit_cards"] is True
    assert multi({"include_unit_cards": False})["include_unit_cards"] is False


def test_repair_offers_fixed_camera_template_and_preserves_old_pins(dashboard, monkeypatch):
    entry = dashboard.hass.entry = _multi_entry()
    entry.data[CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION] = "card-consolidated-v4:1,2"
    base = frontend._doorstation_card("camera.door", entry.entry_id)
    old_pin = {**base, "unit_id": "2", "name": "Keep this name"}
    del old_pin["card_type"]
    del old_pin["entry_id"]
    cards = [base, deepcopy(old_pin)]
    dashboard._store.async_load.return_value = {"config": {"views": [{"path": "home", "cards": cards}]}}
    entities = {
        "c300x-123456abcdef_unit_1_camera": "camera.garden",
        "c300x-123456abcdef_unit_2_camera": "camera.garage",
    }
    monkeypatch.setattr(frontend, "_resolve_registry_entity_id", lambda *args: entities.get(args[-1]))
    for _ in range(2):
        asyncio.run(frontend._async_setup_lovelace_cards(dashboard.hass, entry, view_path="home"))
    assert cards == [base, old_pin, {**base, "card_type": "outdoor_unit", "entity": "camera.garden", "unit_id": "1"}]
    dashboard._store.async_save.assert_awaited_once()
    assert not card_setup_handled(entry)


@pytest.mark.parametrize("existing", [False, True])
def test_repair_adds_only_missing_outdoor_unit_cards(dashboard, monkeypatch, existing):
    entry = dashboard.hass.entry = _multi_entry()
    base = frontend._doorstation_card("camera.door", entry.entry_id)
    cards = [{"type": "vertical-stack", "cards": [
        {"type": base["type"], "entity": "camera.side", "name": "Custom side door"},
    ]}, {**base, "entity": "camera.other", "unit_id": "2"}] if existing else []
    original = deepcopy(cards)
    dashboard._store.async_load.return_value = {"config": {"views": [{"path": "home", "cards": cards}]}}
    monkeypatch.setattr(frontend, "_resolve_registry_entity_id", lambda *args: {
        "c300x-123456abcdef_unit_1_camera": "camera.side",
    }.get(args[-1]))
    for _ in range(2):
        asyncio.run(frontend._async_setup_lovelace_cards(dashboard.hass, entry, view_path="home"))
    assert cards[:len(original)] == original
    assert [(c["entity"], c.get("unit_id")) for c in cards[len(original):]] == (
        [("camera.door", None), ("camera.door", "2")] if existing else
        [("camera.door", None), ("camera.side", "1"), ("camera.door", "2")]
    )
    dashboard._store.async_save.assert_awaited_once()


def test_repair_counts_an_audio_unit_card_as_its_units_card(dashboard, monkeypatch):
    entry = _multi_entry()
    base = frontend._doorstation_card("camera.door", entry.entry_id)
    monkeypatch.setattr(frontend, "_resolve_registry_entity_id", lambda *args: {
        "c300x-123456abcdef_unit_1_camera": "camera.side",
    }.get(args[-1]))
    # The card editor's card of an outdoor unit without a camera.
    audio = {**base, "card_type": "audio_unit", "entity": "camera.side", "device_id": "side"}
    missing = frontend._missing_cards(dashboard.hass, entry, {"cards": [audio]}, "camera.door", ("1", "2"))
    assert missing == [base, {**base, "card_type": "outdoor_unit", "unit_id": "2"}]


@pytest.fixture
def dashboard(monkeypatch):
    hass = SimpleNamespace(
        config=SimpleNamespace(recovery_mode=False),
        bus=SimpleNamespace(async_fire=Mock()),
        data={},
        entry=SimpleNamespace(entry_id="entry", data={}, options={}),
    )
    hass.config_entries = SimpleNamespace(async_get_entry=lambda _: hass.entry)
    # Keep HA's load/save behavior; replace only its storage and lookup boundaries.
    dashboard = object.__new__(LovelaceStorage)
    dashboard.hass = hass
    dashboard.config = None
    dashboard._data = None
    dashboard._json_config = None
    dashboard._store = SimpleNamespace(async_load=AsyncMock(), async_save=AsyncMock())
    monkeypatch.setattr(frontend, "_resolve_doorbell_camera_entity_id", lambda *_: "camera.door")
    monkeypatch.setattr(frontend, "_storage_lovelace_dashboard", lambda *_: (None, dashboard))
    return dashboard


@pytest.mark.parametrize("view_input", ["doors", "/lovelace/doors"])
@pytest.mark.parametrize("builtin", [None, SimpleNamespace(mode="yaml")])
def test_an_explicit_default_dashboard_never_falls_back_to_another_dashboard(monkeypatch, view_input, builtin):
    other = SimpleNamespace(
        mode="storage", async_load=AsyncMock(return_value={"views": []}), async_save=AsyncMock(),
    )
    dashboards = {"wall": other}
    if builtin is not None:
        dashboards[None] = builtin
    monkeypatch.setattr(frontend, "_storage_lovelace_dashboards", lambda _: (dashboards, "storage"))
    monkeypatch.setattr(frontend, "_resolve_doorbell_camera_entity_id", lambda *_: "camera.door")
    hass = SimpleNamespace()
    target, view = frontend._normalize_lovelace_target("__default__", view_input)

    with pytest.raises(frontend._LovelaceCardSetupError, match="lovelace_storage_unavailable"):
        asyncio.run(frontend._async_setup_lovelace_cards(
            hass, _multi_entry(), dashboard_path=target, view_path=view, units=(),
        ))

    other.async_load.assert_not_awaited()
    other.async_save.assert_not_awaited()
    assert frontend._storage_lovelace_dashboard(hass) == ("wall", other)


@pytest.mark.parametrize("error", [
    OSError("transient read failure"),
    RuntimeError("unexpected read failure"),
    HomeAssistantError("storage unavailable"),
    asyncio.CancelledError(),
])
def test_frontend_repair_read_failure_never_overwrites_existing_dashboard(dashboard, error):
    original = {"config": {"views": [{
        "path": "family", "title": "Family",
        "cards": [{"type": "entities", "entities": ["light.kitchen"]}],
    }]}}
    stored = deepcopy(original)
    dashboard._store.async_load.side_effect = [error, stored]
    expected = asyncio.CancelledError if isinstance(error, asyncio.CancelledError) else frontend._LovelaceCardSetupError
    with pytest.raises(expected) as raised:
        asyncio.run(frontend._async_setup_lovelace_cards(dashboard.hass, dashboard.hass.entry))
    if expected is frontend._LovelaceCardSetupError:
        assert raised.value.error_key == "lovelace_config_invalid"
        assert raised.value.__cause__ is error
    assert stored == original
    dashboard._store.async_load.assert_awaited_once()
    dashboard._store.async_save.assert_not_awaited()
    dashboard.hass.bus.async_fire.assert_not_called()


@pytest.mark.parametrize("stored", [None, {"config": None}])
def test_frontend_repair_preserves_automatic_overview(dashboard, stored):
    dashboard._store.async_load.return_value = stored

    async def repair():
        with pytest.raises(frontend._LovelaceCardSetupError, match="lovelace_automatic"):
            await frontend._async_setup_lovelace_cards(dashboard.hass, dashboard.hass.entry)
        assert await dashboard.async_get_info() == {"mode": "auto-gen"}

    asyncio.run(repair())
    dashboard._store.async_save.assert_not_awaited()
    dashboard.hass.bus.async_fire.assert_not_called()


def test_frontend_repair_accepts_explicitly_empty_stored_dashboard(dashboard):
    dashboard._store.async_load.return_value = {"config": {"views": []}}
    result = asyncio.run(frontend._async_setup_lovelace_cards(dashboard.hass, dashboard.hass.entry))
    assert result == "/lovelace/c300x"
    dashboard._store.async_save.assert_awaited_once()
    saved = dashboard._store.async_save.call_args.args[0]["config"]
    assert saved["views"][0]["sections"][0]["cards"][0]["entity"] == "camera.door"


@pytest.mark.parametrize("layout", [
    pytest.param({"cards": [{"type": "entities", "entities": ["light.kitchen"]}]}, id="default-masonry"),
    pytest.param({"type": "masonry", "cards": []}, id="explicit-masonry"),
    pytest.param({"type": "masonry", "sections": [{"type": "grid", "cards": []}]}, id="masonry-with-inert-sections"),
    pytest.param({"type": "sections"}, id="sections-missing-list"),
    pytest.param({"type": "sections", "sections": []}, id="sections-empty-list"),
    pytest.param({"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "entities", "entities": ["light.kitchen"]},
    ]}]}, id="sections-existing-list"),
])
def test_frontend_repair_inserts_into_actual_view_layout_and_is_idempotent(dashboard, layout):
    view = {"path": "home", "title": "Home", **deepcopy(layout)}
    unrelated = {"path": "other", "cards": [{"type": "markdown", "content": "Keep"}]}
    config = {"views": [view, deepcopy(unrelated)]}
    dashboard._store.async_load.return_value = {"config": config}

    async def repair_twice():
        for _ in range(2):
            assert await frontend._async_setup_lovelace_cards(
                dashboard.hass, dashboard.hass.entry, view_path="home",
            ) == "/lovelace/home"

    asyncio.run(repair_twice())
    if layout.get("type") == "sections":
        cards = view["sections"][0]["cards"]
        assert "cards" not in view
        before = layout.get("sections") or [{"cards": []}]
        original_cards = before[0]["cards"]
    else:
        cards = view["cards"]
        assert view.get("sections") == layout.get("sections")
        original_cards = layout.get("cards", [])
    assert cards[:-1] == original_cards
    assert cards[-1]["type"] == "custom:c300x-doorbell-call-card"
    assert cards[-1]["entity"] == "camera.door"
    assert view.get("type") == layout.get("type")
    assert config["views"][1] == unrelated
    dashboard._store.async_save.assert_awaited_once()


@pytest.mark.parametrize("view_type", [None, "masonry", "sections"])
def test_frontend_repair_preserves_existing_card_without_duplicates(dashboard, view_type):
    card = {"type": "custom:c300x-doorbell-call-card", "entity": "camera.door", "name": "My door"}
    view = {"path": "home", "title": "Home"}
    if view_type is not None:
        view["type"] = view_type
    if view_type == "sections":
        view["sections"] = [{"type": "grid", "cards": [card]}]
    else:
        view["cards"] = [card]
    config = {"views": [view]}
    original = deepcopy(config)
    dashboard._store.async_load.return_value = {"config": config}

    async def repair_twice():
        for _ in range(2):
            await frontend._async_setup_lovelace_cards(
                dashboard.hass, dashboard.hass.entry, view_path="home",
            )

    asyncio.run(repair_twice())
    assert config == original
    dashboard._store.async_save.assert_not_awaited()


@pytest.mark.parametrize("sections", ["invalid", [None], [{"cards": "invalid"}]])
def test_frontend_repair_rejects_invalid_sections_instead_of_using_hidden_cards(sections):
    view = {"type": "sections", "sections": sections, "cards": []}
    original = deepcopy(view)
    with pytest.raises(frontend._LovelaceCardSetupError):
        frontend._cards_for_view(view)
    assert view == original
