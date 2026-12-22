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
    flow._setup_connection = connection
    flow._setup_feature_data = {"video_enabled": False}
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
        + {"options": "", "user": "user_"}[area]
        + "device_activations",
    )
    return flow, asyncio.run(step()), calls


def test_shortcuts_do_not_load_the_inventory_and_return_to_devices(monkeypatch):
    from tests.test_config_flow_helpers import _options_flow

    flow, _, calls = exercise(monkeypatch, "options", _empty_archive("ok"), {"units": []})
    flow = _options_flow(flow._config_entry)
    calls.clear()
    menu = asyncio.run(flow.async_step_devices())
    assert menu["menu_options"] == [
        "stair_light_settings", "manual_functions", "event_filters", "device_activations", "init",
    ]
    assert asyncio.run(flow.async_step_stair_light_settings())["step_id"] == "stair_light_settings"
    assert asyncio.run(flow.async_step_manual_functions())["step_id"] == "manual_functions"
    filters = asyncio.run(flow.async_step_event_filters())["data_schema"]({})
    assert filters == {"local_door_events_only": False, "local_light_events_only": False}
    filters["local_light_events_only"] = True
    assert asyncio.run(flow.async_step_event_filters(filters))["step_id"] == "devices"
    assert flow._config_entry.options["local_light_events_only"] is True
    assert not calls


@pytest.mark.parametrize("area", ["user", "options"])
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
    if area == "options":
        assert fields == {"inventory_action": "done"}
    else:
        assert fields == {"inventory_action": "stair_light", "local_door_events_only": False,
                          "local_light_events_only": False}
    assert form["data_schema"]({"inventory_action": "done"})["inventory_action"] == "done"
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
    assert "Not discovered" in form["description_placeholders"]["station_records"]
    assert "Not discovered" not in form["description_placeholders"]["observed_records"]
    for value in ("[Bild](", "<script>", "private", "Schloss"):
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
        ("missing", False, "kein Stationsarchiv"),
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


def _empty_archive(state="ok", **overrides):
    return {
        "ok": True,
        "archive": state,
        "partial": False,
        "truncated": False,
        "items": [],
        **overrides,
    }


@pytest.mark.parametrize("area", ["user", "options"])
@pytest.mark.parametrize("state", ["ok", "empty", "missing"])
def test_empty_archive_shows_reported_default_and_refreshes_bus_discovery(
    monkeypatch, area, state
):
    units = {
        "default_unit": "24",
        "units": [
            {
                "id": "24",
                "where": "24#2",
                "source": "default",
                "default": True,
                "name": "Hoftor",
                "on_demand_supported": True,
                "lock_where": "98",
            }
        ],
    }
    flow, form, calls = exercise(monkeypatch, area, _empty_archive(state), units)
    reads = [
        URL + path
        for path in ("station/inventory", "outdoor-units", "cameras", "activations")
    ]

    def check(page):
        sections = page["description_placeholders"]
        default, seen = sections["station_records"], sections["observed_records"]
        assert "Standard-Außenstelle" in default and "Hoftor" in default
        assert "ID: 24" in default and "Busadresse: 24#2" in default
        assert "Kamera" in default and "Videoabruf unterstützt" in default
        assert "Hoftor" not in seen and "98" not in str(sections)
        assert str(sections).count("Klingele jetzt") == 1
        assert "Benutze die weiteren Geräte" in seen
        assert "Bestand erneut lesen" in seen
        return seen

    assert "Noch keine Außenstelle" in check(form)
    assert calls == reads
    units["units"].append({"id": "31", "where": "31", "source": "seen", "name": "Hof"})
    step = {"user": "user_", "options": ""}[area]
    refresh = getattr(flow, f"async_step_{step}device_activations")
    assert "Hof · 31" in check(asyncio.run(refresh({"inventory_action": "refresh"})))
    assert calls == reads * 2


@pytest.mark.parametrize("state", ["ok", "empty", "missing"])
@pytest.mark.parametrize("entrance_source", ["archive", "seen", None])
def test_empty_archive_shows_assumed_entrance_only_without_an_entrance_report(
    monkeypatch, state, entrance_source
):
    units = [{"id": "30", "where": "30", "source": entrance_source, "name": "Tor"}]
    _, form, _ = exercise(
        monkeypatch,
        "options",
        _empty_archive(state),
        {"units": units if entrance_source else []},
        extra={
            "cameras": {
                "ok": True,
                "items": [
                    {
                        "id": "tvcc_22",
                        "type": "tvcc",
                        "name": "Nord",
                        "where": "22",
                        "executable": False,
                    }
                ],
            },
            "activations": {
                "items": [
                    {
                        "id": "station_stair_light",
                        "type": "stair_light",
                        "name": "Flur",
                        "source": "station",
                        "address": "11",
                    }
                ]
            },
        },
    )
    sections = form["description_placeholders"]
    rows = sections["station_records"]
    assert "Nord · 22" in rows and "Flur · 11" in rows
    assert ("Angenommen: Standard-Außenstelle mit Kamera" in rows) == (
        entrance_source is None
    )
    assert ("Tor · 30" in rows) == (entrance_source == "archive")
    assert ("Tor · 30" in sections["observed_records"]) == (entrance_source == "seen")
    assert sections["observed_records"].count("Klingele jetzt") == 1


@pytest.mark.parametrize("state", ["ok", "empty", "missing"])
def test_empty_archive_with_no_report_has_only_an_assumed_default(monkeypatch, state):
    _, form, _ = exercise(monkeypatch, "user", _empty_archive(state), {"units": []})
    sections = form["description_placeholders"]
    assert "Angenommen: Standard-Außenstelle mit Kamera" in sections["station_records"]
    assert "ID:" not in str(sections) and "Busadresse:" not in str(sections)
    assert "Kamera" not in sections["observed_records"] and "Türschloss" not in str(
        sections
    )


def test_native_blank_archive_has_a_distinct_non_authoritative_status(monkeypatch):
    flow, _, _ = exercise(
        monkeypatch, "options", _empty_archive("empty"), {"units": []}
    )
    assert flow._devices_snapshot.status == "empty"
    assert not flow._devices_snapshot.configured and not flow._devices_snapshot.observed


@pytest.mark.parametrize(
    ("archive", "status"),
    [
        (_empty_archive("invalid"), "unavailable"),
        (_empty_archive("unreadable"), "unavailable"),
        (C300XAgentApiUnsupportedError(), "unavailable"),
        (_empty_archive(partial=True), "partial"),
        (_empty_archive(truncated=True), "truncated"),
    ],
)
def test_independent_default_is_visible_without_claiming_an_empty_archive(
    monkeypatch, archive, status
):
    flow, form, _ = exercise(
        monkeypatch,
        "options",
        archive,
        {
            "default_unit": "23",
            "units": [
                {
                    "id": "23",
                    "where": "23#2",
                    "source": "default",
                    "on_demand_supported": False,
                    "lock_where": "88",
                },
            ],
        },
    )
    assert flow._devices_snapshot.status == status
    sections = form["description_placeholders"]
    rows = sections["station_records"]
    assert "ID: 23" in rows and "Busadresse: 23#2" in rows
    assert "Videoabruf nicht unterstützt" in rows
    if status == "unavailable":
        assert "nicht verfügbar" in rows
    assert "Angenommen" not in rows and "88" not in rows
    assert (
        "Klingele jetzt" not in str(sections)
        and "23" not in sections["observed_records"]
    )


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"on_demand_supported": False}, "nicht unterstützt"),
        ({"on_demand_supported": 1}, "nicht bestätigt"),
        ({"unit_stream_supported": True}, "Videoabruf unterstützt"),
        ({"unit_stream_supported": False}, "nicht bestätigt"),
    ],
)
def test_reported_default_does_not_promise_unsupported_video(
    monkeypatch, flags, expected
):
    _, form, _ = exercise(
        monkeypatch,
        "options",
        _empty_archive(),
        {
            "units": [
                {
                    "id": "32",
                    "where": "32",
                    "source": "default",
                    "default": True,
                    **flags,
                }
            ]
        },
    )
    rows = form["description_placeholders"]["station_records"]
    assert "ID: 32" in rows and expected in rows and "Angenommen" not in rows


@pytest.mark.parametrize(
    "archive",
    [
        _empty_archive(partial=True),
        _empty_archive(truncated=True),
        _empty_archive("missing", partial=True),
        _empty_archive("missing", truncated=True),
        _empty_archive("missing", ok=False),
        _empty_archive("empty", partial=True),
        _empty_archive("empty", truncated=True),
        _empty_archive(
            "empty", items=[{"type": "outdoor_unit", "name": "", "address": "20"}]
        ),
        _empty_archive("invalid"),
        _empty_archive("unreadable"),
        C300XAgentApiAuthError(),
        C300XAgentApiConnectionError("offline"),
        C300XAgentApiUnsupportedError(),
    ],
)
def test_unconfirmed_empty_reports_never_show_fresh_install_advice(
    monkeypatch, archive
):
    _, form, _ = exercise(monkeypatch, "options", archive, {"units": []})
    text = str(form["description_placeholders"])
    assert "Standard-Außenstelle" not in text and "Klingele jetzt" not in text


@pytest.mark.parametrize(
    "error", [C300XAgentApiAuthError(), C300XAgentApiConnectionError("offline")]
)
def test_failed_supplemental_read_is_not_a_generic_default(monkeypatch, error):
    _, form, calls = exercise(monkeypatch, "options", _empty_archive(), error)
    sections = str(form["description_placeholders"])
    assert "nicht verfügbar" in sections and "Standard-Außenstelle" not in sections
    assert calls == [URL + "station/inventory", URL + "outdoor-units"]


def test_gateway_error_keeps_later_reports_without_fresh_install_claim(monkeypatch):
    _, form, _ = exercise(
        monkeypatch,
        "user",
        _empty_archive("missing"),
        C300XAgentApiConnectionError("gateway timeout", http_status=504),
        extra={
            "activations": {
                "items": [
                    {
                        "id": "station_stair_light",
                        "type": "stair_light",
                        "name": "Flur",
                        "address": "11",
                        "source": "station",
                    }
                ]
            }
        },
    )
    sections = form["description_placeholders"]
    assert "Flur · 11" in sections["station_records"]
    assert "nicht verfügbar" in sections["station_records"]
    assert "Klingele jetzt" not in str(sections) and "Angenommen" not in str(sections)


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
            for key in (
                "missing",
                "default_reported",
                "default_assumed",
                "video_supported",
                "video_unsupported",
                "video_unconfirmed",
                "discovery_hint",
            ):
                assert labels[key] == expected[key] and labels[key]
            refresh = json.loads(
                (COMPONENT / "translations" / f"{language}.json").read_text()
            )["selector"]["inventory_action"]["options"]["refresh"]
            assert refresh in labels["discovery_hint"]
            assert labels == expected

    asyncio.run(load())
