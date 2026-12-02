"""Card repair writes to the same Overview store the HA frontend reads."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x import repair_flows_frontend as flow
from custom_components.bticino_c300x.card_inventory import card_setup_handled


def _store(title, mode="storage"):
    config = {"views": []}
    return SimpleNamespace(
        config={"title": title}, mode=mode, async_load=AsyncMock(return_value=config),
        async_save=AsyncMock(),
    )


@pytest.mark.parametrize("target", [None, "__default__", "lovelace", "/lovelace/doors"])
def test_overview_prefers_visible_named_dashboard(monkeypatch, target):
    legacy, visible, custom = _store("Old"), _store("Overview"), _store("BTicino")
    dashboards = {None: legacy, "dashboard-bticino": custom, "lovelace": visible}
    monkeypatch.setattr(flow, "_storage_lovelace_dashboards", lambda _: (dashboards, "storage"))
    monkeypatch.setattr(flow, "_resolve_doorbell_camera_entity_id", lambda *_: "camera.door")
    monkeypatch.setattr(flow, "_resolve_registry_entity_id", lambda *_: None)
    entry = SimpleNamespace(entry_id="entry", data={"station_id": "c300x-123456abcdef", "outdoor_units": {
        "default_unit": "20", "units": [{"id": str(n), "where": str(n)} for n in (20, 21, 22)]}})
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: entry))
    if target == "/lovelace/doors":
        target, view = flow._normalize_lovelace_target("dashboard-bticino", target)
    else:
        view = "doors"
    for _ in range(2):
        path = asyncio.run(flow._async_setup_lovelace_cards(
            hass, entry, dashboard_path=target, view_path=view, units=("21", "22"),
        ))
        assert path == "/lovelace/doors"
    legacy.async_load.assert_not_awaited()
    custom.async_load.assert_not_awaited()
    visible.async_save.assert_awaited_once()
    cards = visible.async_save.await_args.args[0]["views"][0]["sections"][0]["cards"]
    assert [card.get("unit_id") for card in cards] == [None, "21", "22"]
    labels = [option["label"] for option in flow._dashboard_select_options(None)]
    assert labels.count("Overview (/lovelace)") == 1
    assert "Old (/lovelace)" not in labels


def test_readonly_overview_cannot_write_through_to_hidden_store(monkeypatch):
    legacy, visible, custom = _store("Old"), _store("Overview", "yaml"), _store("Other")
    monkeypatch.setattr(flow, "_storage_lovelace_dashboards", lambda _: (
        {None: legacy, "lovelace": visible, "other": custom}, "storage",
    ))
    with pytest.raises(flow._LovelaceCardSetupError, match="lovelace_storage_unavailable"):
        flow._storage_lovelace_dashboard(None, "__default__")
    assert flow._storage_lovelace_dashboard(None) == ("other", custom)
    assert flow._dashboard_select_options(None) == [{"label": "Other (/other)", "value": "other"}]


def test_repair_for_hidden_destination_does_not_suppress_new_offer():
    entry = SimpleNamespace(data={"frontend_card_setup_repair_version": "card-consolidated-v3:21,22"}, options={})
    assert not card_setup_handled(entry, ("21", "22"))
