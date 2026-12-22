"""Only the selected monitor's recent, still visible visits can be enlarged."""

import asyncio
from types import SimpleNamespace

import pytest
from aiohttp import web
from homeassistant.config_entries import ConfigEntryState
from yarl import URL

from custom_components.bticino_c300x import dashboard_visitors as visitors
from custom_components.bticino_c300x.const import (
    CONF_SHARED_SECRET,
    CONF_STATION_ID,
    DOMAIN,
)


def test_display_visit_binding(monkeypatch):
    asyncio.run(_display_visit_binding(monkeypatch))


async def _display_visit_binding(monkeypatch):
    entry = SimpleNamespace(
        entry_id="a", domain=DOMAIN, state=ConfigEntryState.LOADED, options={},
        data={CONF_SHARED_SECRET: "a" * 64, "device_ui_enabled": True},
        runtime_data=SimpleNamespace(display_image_base_url="http://ha.local"),
    )
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _: entry))
    item = {"at": 1700000000, "unit": "20", "outcome": "answered", "id": "visit",
            "snapshot": {"name": "photo"}}
    records = [item]
    async def disk(*args):
        return b"jpeg"
    manager = SimpleNamespace(
        entry=entry, closed=False, lock=asyncio.Lock(), disk_job=disk,
        journal=SimpleNamespace(items=lambda *, limit: records[:limit], closed=False), image_shown=lambda _: True,
    )
    monkeypatch.setattr(visitors, "get_snapshots", lambda *_: manager)
    monkeypatch.setattr(visitors, "entry_device_ui_enabled", lambda _: True)
    assert visitors.visitor_page(hass, entry, "de") is None
    entry.options["dashboard_visitors"] = True
    page = visitors.visitor_page(hass, entry, "de")
    row = page["visitors"]["rows"][0]
    assert "20" in row["label"] and "photo" not in row["source"]
    assert row["label"] == "Angenommen · Außenstelle 20"
    assert "2023" in row["date"] and row["stamped"]
    records.extend([{**item, "outcome": "missed"}, {**item, "outcome": "unknown", "unit": None}])
    entry.options["snapshot_timestamp"] = False
    rows = visitors.visitor_page(hass, entry, "en")["visitors"]["rows"]
    assert [r["label"] for r in rows] == ["Answered · Outdoor unit 20", "Missed · Outdoor unit 20", "Visit"]
    assert not any(r["stamped"] for r in rows)
    del records[1:]
    url = URL(row["source"])
    req = SimpleNamespace(app={"hass": hass}, query=url.query)
    view = visitors.DisplayVisitorImage()
    assert (await view.get(req, "a", "visit")).body == b"jpeg"
    entry.options["smart_home_missed_only"] = True
    assert visitors.visitor_page(hass, entry, "de") is None
    with pytest.raises(web.HTTPNotFound):
        await view.get(req, "a", "visit")
    item["outcome"] = "missed"
    assert visitors.visitor_page(hass, entry, "de")["visitors"]["rows"][0]["label"].startswith("Verpasst")
    entry.options["smart_home_missed_only"] = False
    with pytest.raises(web.HTTPNotFound):
        await view.get(req, "a", "another")
    item["snapshot"] = {"name": "new"}
    with pytest.raises(web.HTTPNotFound):
        await view.get(req, "a", "visit")
    item["snapshot"] = {"name": "photo"}
    async def revoke(*args):
        entry.options["dashboard_visitors"] = False
        return b"jpeg"
    manager.disk_job = revoke
    with pytest.raises(web.HTTPNotFound):
        await view.get(req, "a", "visit")


def test_visit_labels_use_this_monitors_outdoor_device(monkeypatch):
    entry = SimpleNamespace(entry_id="a", data={CONF_STATION_ID: "door"}, options={"dashboard_visitors": True})
    device = SimpleNamespace(name_by_user=None, name="Outdoor unit 20", config_entries={"a"})
    items = [{"at": 1700000000, "unit": "20", "outcome": status}
             for status in ("missed", "answered", "unknown")]

    def lookup(*, identifiers):
        assert identifiers == {(DOMAIN, "door:unit:20")}
        return device

    monkeypatch.setattr(visitors, "visitors_enabled", lambda _: True)
    monkeypatch.setattr(visitors, "get_snapshots", lambda *_: None)
    monkeypatch.setattr(visitors, "_recent", lambda _: items)
    monkeypatch.setattr("homeassistant.helpers.device_registry.async_get",
                        lambda _: SimpleNamespace(async_get_device=lookup))

    def labels():
        return [r["label"] for r in visitors.visitor_page(None, entry, "en")["visitors"]["rows"]]

    assert labels() == ["Missed · Outdoor unit 20", "Answered · Outdoor unit 20", "Outdoor unit 20"]
    device.name_by_user = "Front door"
    assert labels() == ["Missed · Front door", "Answered · Front door", "Front door"]
    device.config_entries = {"another"}
    assert labels()[-1] == "Outdoor unit 20"
