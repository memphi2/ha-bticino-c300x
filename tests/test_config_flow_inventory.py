from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.helpers import aiohttp_client, translation

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.api import (
    C300XAgentApi,
    C300XAgentApiAuthError,
    C300XAgentApiConnectionError,
    C300XAgentApiUnsupportedError,
)

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
URL = "/api/v1/"


def exercise(monkeypatch, area, inventory, units, *, token="test-access", extra=None):
    connection = {
        "agent_host": "inventory.invalid",
        "agent_token": token,
        "maintenance_token": "do-not-forward",
    }
    entry = SimpleNamespace(
        data=connection, options={}, runtime_data=None, entry_id="entry"
    )
    flow = (
        config_flow.BticinoC300XOptionsFlow(entry)
        if area == "options"
        else config_flow.BticinoC300XConfigFlow()
    )
    flow.hass = SimpleNamespace(config=SimpleNamespace(language="de"))
    flow.context = {"source": area}
    flow.async_show_form = lambda **kwargs: kwargs
    flow._setup_connection = flow._reconfigure_connection = connection
    flow._setup_feature_data = flow._reconfigure_feature_data = {"video_enabled": False}
    if area == "reconfigure":
        entry.data = {**connection, "agent_host": "old.invalid"}
    flow._get_reconfigure_entry = lambda: entry
    monkeypatch.setattr(
        aiohttp_client, "async_get_clientsession", lambda hass: object()
    )
    labels = json.loads((COMPONENT / "translations/de.json").read_text())["selector"]

    async def translations(hass, language, category, integrations):
        return {
            f"component.bticino_c300x.selector.{key}.options.{k}": v
            for key, item in labels.items()
            for k, v in item.get("options", {}).items()
        }

    monkeypatch.setattr(translation, "async_get_translations", translations)
    calls = []

    async def request(self, method, path, **kwargs):
        assert method == "GET" and self._token == token and not self._maintenance_token
        assert self._base_url.startswith("http://inventory.invalid:")
        calls.append(path)
        result = {
            "station/inventory": inventory,
            "outdoor-units": units,
            "activations": {"ok": True, "items": []},
            "cameras": {"ok": True, "items": []},
            **(extra or {}),
        }[path.removeprefix(URL)]
        if isinstance(result, Exception):
            raise result
        return await result() if callable(result) else result

    monkeypatch.setattr(C300XAgentApi, "_request_json", request)
    step = getattr(
        flow,
        "async_step_"
        + {"options": "", "user": "user_", "reconfigure": "reconfigure_"}[area]
        + "device_activations",
    )
    return flow, asyncio.run(step()), calls


@pytest.mark.parametrize("area", ["user", "options", "reconfigure"])
def test_inventory_is_the_first_read_only_view_for_every_flow(monkeypatch, area):
    archive = {
        "ok": True,
        "archive": "ok",
        "truncated": False,
        "items": [
            {"type": "outdoor_unit", "name": "Garten", "address": "20#2"},
            {"type": "external_intercom", "name": "Wohnung", "address": "31"},
            {"type": "tvcc", "name": "[Bild](#bad)\n<script>", "address": "22"},
            {
                "type": "ip_camera",
                "name": "Flur",
                "address": "",
                "url": "rtsp://user:secret@private",
            },
        ],
    }
    units = {
        "units": [
            {"id": "21", "where": "21", "source": "seen", "name": "Hoftor"},
            {"id": "28", "where": "28", "source": "default", "name": "Not discovered"},
        ]
    }
    _, form, calls = exercise(monkeypatch, area, archive, units)
    assert sorted(calls) == [URL + "outdoor-units", URL + "station/inventory"]
    fields = form["data_schema"]({})
    assert fields == {"inventory_action": "done"}
    text = "\n".join(form["description_placeholders"].values())
    for value in (
        "Garten",
        "20#2",
        "Wohnung",
        "31",
        "TVCC",
        "22",
        "Flur",
        "Hoftor",
        "21",
    ):
        assert value in text
    assert "&#91;Bild&#93;" in text and "&#60;script&#62;" in text
    for value in ("[Bild](", "<script>", "private", "Not discovered", "Schloss"):
        assert value not in text


def test_configured_sources_with_no_playable_target_and_no_inferred_locks(monkeypatch):
    # Synthetic installer-shaped records, not a captured station archive.
    items = [
        {"type": kind, "name": f"Test {kind} {n}", "address": str(n)}
        for n in (20, 21, 22)
        for kind in ("outdoor_unit", "lock")
    ]
    items += [
        {"type": kind, "name": name, "address": address, "executable": False}
        for kind, name, address in [
            ("external_intercom", "Contact A", "13"),
            ("vde_camera", "Camera B", "41"),
            ("tvcc", "Camera C", "44"),
        ]
    ]
    _, form, calls = exercise(
        monkeypatch,
        "user",
        {"ok": True, "archive": "ok", "truncated": False, "items": items},
        {"units": []},
    )
    rows = form["description_placeholders"]["station_records"].splitlines()
    assert len(rows) == 9
    assert "- Externe Sprechverbindung · Contact A · 13" in rows
    assert "- Türkommunikationskamera · Camera B · 41" in rows
    assert "- TVCC-Kamera · Camera C · 44" in rows
    assert URL + "cameras" not in calls


@pytest.mark.parametrize(
    ("status", "truncated", "expected"),
    [
        ("ok", False, "keine eingerichteten"),
        ("ok", True, "Darstellungsgrenze"),
        ("missing", False, "nicht verfügbar"),
        ("unreadable", False, "nicht verfügbar"),
        ("invalid", False, "nicht verfügbar"),
        ("too_large", False, "nicht verfügbar"),
    ],
)
def test_empty_partial_and_unavailable_are_distinct(
    monkeypatch, status, truncated, expected
):
    _, form, _ = exercise(
        monkeypatch,
        "user",
        {"ok": True, "archive": status, "truncated": truncated, "items": []},
        {"units": []},
    )
    sections = form["description_placeholders"]
    assert expected in sections["station_records"]
    assert "Noch keine Außenstelle" in sections["observed_records"]


def test_unsupported_inventory_still_lists_positive_reports_only(monkeypatch):
    _, form, calls = exercise(
        monkeypatch,
        "options",
        C300XAgentApiUnsupportedError(),
        {
            "units": [
                {"source": "archive", "id": "20", "where": "20#2", "name": "Tor"},
                {"id": "22", "where": "22", "name": "Ambiguous"},
            ]
        },
        extra={
            "cameras": {
                "ok": True,
                "items": [
                    {
                        "id": "tvcc_23",
                        "type": "tvcc",
                        "where": "23",
                        "name": "Weg",
                        "executable": False,
                    }
                ],
            },
            "activations": {
                "items": [
                    {
                        "id": "lock_20",
                        "name": "Schloss",
                        "type": "lock",
                        "address": "20",
                        "source": "station",
                    },
                    {
                        "id": "saved",
                        "name": "Manual shadow",
                        "type": "lock",
                        "address": "24",
                        "source": "config",
                    },
                ]
            },
        },
    )
    shown = form["description_placeholders"]
    assert len(calls) == 4 and "nicht verfügbar" in shown["station_records"]
    assert all(
        v in shown["station_records"]
        for v in ("Tor · 20#2", "Weg · 23", "Schloss · 20")
    )
    assert "Manual shadow" not in str(shown) and "Ambiguous" not in str(shown)


@pytest.mark.parametrize(
    "error", [C300XAgentApiAuthError(), C300XAgentApiConnectionError("offline")]
)
def test_definitive_failure_stops_reads_and_refresh_retries(monkeypatch, error):
    flow, form, calls = exercise(monkeypatch, "user", error, {"units": []})
    assert calls == [URL + "station/inventory"]
    assert "nicht verfügbar" in form["description_placeholders"]["station_records"]
    asyncio.run(
        flow.async_step_user_device_activations({"inventory_action": "refresh"})
    )
    assert calls == [URL + "station/inventory"] * 2


def test_overall_deadline_preserves_completed_sections_and_cancels_pending_read(
    monkeypatch,
):
    from custom_components.bticino_c300x import station_inventory

    cancelled = []

    async def stalled():
        try:
            await asyncio.Future()
        finally:
            cancelled.append(True)

    monkeypatch.setattr(station_inventory, "_INVENTORY_TIMEOUT", 0.02)
    _, form, calls = exercise(
        monkeypatch,
        "user",
        {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "items": [{"type": "internal_intercom", "name": "Etage", "address": "14"}],
        },
        stalled,
    )
    assert cancelled == [True] and len(calls) == 2
    assert "Etage · 14" in form["description_placeholders"]["station_records"]
    assert "nicht verfügbar" in form["description_placeholders"]["observed_records"]


def test_no_bearer_no_reads_and_missing_translations_do_not_break_setup(monkeypatch):
    from custom_components.bticino_c300x.station_inventory import (
        Row,
        StationInventory,
        inventory_placeholders,
    )

    _, form, calls = exercise(monkeypatch, "user", {}, {}, token="")
    assert (
        not calls
        and "nicht verfügbar" in form["description_placeholders"]["station_records"]
    )
    shown = inventory_placeholders(
        StationInventory(configured=[Row("tvcc", "", "")]), [], {}
    )
    assert "No bus address" in shown["station_records"]
    assert "unavailable" in shown["observed_records"]


def test_manual_editor_never_targets_discovered_records_or_rereads_the_station(
    monkeypatch,
):
    flow, _, calls = exercise(
        monkeypatch,
        "user",
        {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "items": [{"type": "lock", "name": "Station", "address": "20"}],
        },
        {"units": []},
    )
    manual = asyncio.run(
        flow.async_step_user_device_activations({"inventory_action": "manual"})
    )
    assert set(manual["data_schema"]({})) == {"device_activation_flow_action"}
    refused = asyncio.run(
        flow.async_step_manual_functions(
            {
                "device_activation_flow_action": "remove",
                "device_activation_flow_target": "station_lock_20",
            }
        )
    )
    assert refused["errors"] == {"device_activation_flow_target": "required"}
    asyncio.run(
        flow.async_step_manual_functions({"device_activation_flow_action": "add"})
    )
    asyncio.run(
        flow.async_step_manual_function(
            {
                "device_activation_item_id": "own",
                "device_activation_item_type": "actuator",
                "device_activation_item_name": "Kontakt",
                "device_activation_item_address": "32",
            }
        )
    )
    overview = asyncio.run(
        flow.async_step_manual_functions({"device_activation_flow_action": "done"})
    )
    assert "Kontakt · 32" in overview["description_placeholders"]["manual_records"]
    assert "Station" not in overview["description_placeholders"]["manual_records"]
    assert len(calls) == 2


@pytest.mark.parametrize(
    "records, partial",
    [
        ([{"type": "future", "name": "unexpected metadata", "address": "99"}], False),
        ([], True),
    ],
)
def test_partial_or_unclassified_archive_never_claims_empty(
    monkeypatch, records, partial
):
    known = {
        "type": "stair_light",
        "name": "rtsp://a:veryprivate@host",
        "address": "11",
    }
    _, form, _ = exercise(
        monkeypatch,
        "user",
        {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "partial": partial,
            "items": [known, *records],
        },
        {"units": []},
    )
    shown = form["description_placeholders"]["station_records"]
    assert "nur ein Teil" in shown and "Treppenlicht · Kein Name gemeldet · 11" in shown
    assert "unexpected" not in shown and "veryprivate" not in shown


@pytest.mark.parametrize(
    "source, item_id, expected",
    [
        ("station", "station_stair_light", "11 (von der Station gemeldet)"),
        ("config", "station_stair_light", "Keine Busadresse gemeldet"),
        ("station", "other", "Keine Busadresse gemeldet"),
    ],
)
def test_addressless_archive_stair_light_only_uses_an_explicit_station_address(
    monkeypatch, source, item_id, expected
):
    _, form, calls = exercise(
        monkeypatch,
        "user",
        {
            "ok": True,
            "archive": "ok",
            "truncated": False,
            "items": [{"type": "stair_light", "name": "Hall", "address": ""}],
        },
        {"units": []},
        extra={
            "activations": {
                "items": [
                    {
                        "id": item_id,
                        "name": "",
                        "type": "stair_light",
                        "address": "11",
                        "source": source,
                    }
                ]
            }
        },
    )
    assert calls == [
        URL + "station/inventory",
        URL + "outdoor-units",
        URL + "activations",
    ]
    assert expected in form["description_placeholders"]["station_records"]


def test_ha_loads_the_inventory_vocabulary_before_any_entry_exists(tmp_path):
    from homeassistant import loader
    from homeassistant.core import HomeAssistant

    import custom_components
    from custom_components.bticino_c300x.config_flow_inventory import (
        async_inventory_page,
    )
    from custom_components.bticino_c300x.station_inventory import KINDS

    async def load():
        hass = HomeAssistant(str(tmp_path))
        loader.async_setup(hass)
        domain = "bticino_c300x"
        integration = await hass.async_add_executor_job(
            loader.Integration.resolve_from_root, hass, custom_components, domain
        )
        assert integration is not None
        hass.data[loader.DATA_INTEGRATIONS][domain] = integration
        for language in ("en", "de", "es", "fr", "it"):
            hass.config.language = language
            _, labels = await async_inventory_page(hass, {})
            expected = json.loads(
                (COMPONENT / "translations" / f"{language}.json").read_text()
            )["selector"]["inventory_text"]["options"]
            assert set(expected) >= KINDS
            assert labels == expected

    asyncio.run(load())
