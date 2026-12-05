"""A second station that keeps the default name is told apart by a number."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_NAME

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.config_flow import BticinoC300XConfigFlow
from custom_components.bticino_c300x.const import CONF_AGENT_HOST
from custom_components.bticino_c300x.discovery import (
    C100X_ZEROCONF_TYPE,
    C300X_ZEROCONF_TYPE,
)


def _flow(monkeypatch, *titles, ignored=()):
    monkeypatch.setattr(config_entries.ConfigFlow, "async_show_form", lambda self, **values: values)
    monkeypatch.setattr(config_entries.ConfigFlow, "async_abort", lambda self, **values: values)
    monkeypatch.setattr(config_entries.ConfigFlow, "async_create_entry", lambda self, **values: values)
    entries = [SimpleNamespace(title=title, source="user", unique_id=f"id{index}") for index, title in enumerate(titles)]
    entries += [SimpleNamespace(title=title, source=config_entries.SOURCE_IGNORE, unique_id="ign") for title in ignored]
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow.context = {"source": "user"}
    flow._async_current_entries = lambda: entries
    return flow


def _form_name(form):
    return form["data_schema"]({CONF_AGENT_HOST: "station.invalid"})[CONF_NAME]


@pytest.mark.parametrize(("titles", "expected"), [
    ((), "BTicino C300X"),
    (("BTicino C300X",), "BTicino C300X 2"),
    (("BTicino C300X", "BTicino C300X 2"), "BTicino C300X 3"),
    (("BTicino C300X 2", "Front door"), "BTicino C300X"),
])
def test_manual_setup_proposes_a_name_no_entry_has(monkeypatch, titles, expected):
    flow = _flow(monkeypatch, *titles)
    assert _form_name(asyncio.run(flow.async_step_user())) == expected
    flow._setup_agent_info = {"model": "C300X"}
    assert flow.async_create_entry(title=expected, data={})["title"] == expected


def test_an_ignored_entry_does_not_take_the_name(monkeypatch):
    flow = _flow(monkeypatch, ignored=("BTicino C300X",))
    assert _form_name(asyncio.run(flow.async_step_user())) == "BTicino C300X"


def test_a_kept_default_name_of_a_c100x_is_numbered_after_its_model(monkeypatch):
    flow = _flow(monkeypatch, "BTicino C300X", "BTicino C100X")
    assert _form_name(asyncio.run(flow.async_step_user())) == "BTicino C300X 2"
    flow._setup_agent_info = {"model": "C100X"}
    assert flow.async_create_entry(title="BTicino C300X 2", data={})["title"] == "BTicino C100X 2"
    # A name the user typed stays as typed.
    assert flow.async_create_entry(title="Front door", data={})["title"] == "Front door"


@pytest.mark.parametrize(("service_type", "announced", "expected"), [
    (C300X_ZEROCONF_TYPE, "BTicino C300X", "BTicino C300X 2"),
    (C100X_ZEROCONF_TYPE, "BTicino C100X", "BTicino C100X 2"),
    (C300X_ZEROCONF_TYPE, "Front door", "Front door"),
])
def test_discovery_proposes_a_numbered_default_name(monkeypatch, service_type, announced, expected):
    flow = _flow(monkeypatch, "BTicino C300X", "BTicino C100X")
    flow.context = {"source": "zeroconf"}
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    monkeypatch.setattr(config_flow, "async_follow_proven_move", AsyncMock(return_value=False))
    monkeypatch.setattr(config_flow, "_async_existing_manual_discovery", AsyncMock(return_value=None))
    monkeypatch.setattr(config_flow, "_async_probe_agent", AsyncMock(return_value="missing"))
    asyncio.run(flow.async_step_zeroconf(SimpleNamespace(
        host="new.local", port=8091, properties={"id": "new-station", "name": announced},
        type=service_type, name=f"x.{service_type}",
    )))
    assert flow.context["title_placeholders"] == {"name": expected}
    assert flow._setup_connection[CONF_NAME] == expected
    flow._setup_agent_info = {"model": "C100X" if service_type == C100X_ZEROCONF_TYPE else "C300X"}
    assert flow.async_create_entry(title=expected, data={})["title"] == expected
