"""The station's Intercom call event entity, from the agent's intercom.call events."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from homeassistant.components.event import EventEntity

from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.const import CONF_STATION_ID
from custom_components.bticino_c300x.event import (
    C300XIntercomCallEventEntity,
    C300XStairLightEventEntity,
)
from custom_components.bticino_c300x.event import async_setup_entry as event_setup
from custom_components.bticino_c300x.event_payload import intercom_call_event

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
TYPES = ["incoming", "outgoing", "peer_identified", "answered", "ended"]


@pytest.fixture(autouse=True)
def fired_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        EventEntity, "_trigger_event", lambda self, kind, attrs: self.fired.append((kind, attrs)), raising=False,
    )


def _entry(capabilities: dict[str, Any], entry_id: str = "entry-1") -> Any:
    return SimpleNamespace(
        entry_id=entry_id, title="Door", data={CONF_STATION_ID: "c300x-0123456789ab"}, options={},
        runtime_data=SimpleNamespace(
            calls=C300XCallRegistry(), capabilities=capabilities, agent_info={},
            connection_state=SimpleNamespace(available=True),
        ),
        async_on_unload=lambda _cancel: None,
    )


def _entity(entry: Any) -> Any:
    added: list[Any] = []
    asyncio.run(event_setup(SimpleNamespace(), entry, added.extend))  # type: ignore[arg-type]
    (entity,) = [item for item in added if isinstance(item, C300XIntercomCallEventEntity)]
    entity.fired = []
    return entity


def _send(entity: Any, entry_id: str = "entry-1", key: str = "intercom_call", **data: Any) -> None:
    """An agent event as the webhook puts it on the bus."""

    entity._agent_event(SimpleNamespace(data={"event_type": key, "entry_id": entry_id, "data": data}))


def _call(phase: str, direction: str, peer: str | None, *, kind: str | None = "internal", answered: bool = False,
          update: bool = False, **more: Any) -> dict[str, Any]:
    return {"phase": phase, "direction": direction, "kind": kind, "peer": peer, "call_seq": 1,
            "answered": answered, "update": update, **more}


def _attributes(direction: str, kind: str | None, peer: str | None, phase: str, answered: bool,
                reason: str | None = None, requested_kind: str | None = None) -> dict[str, Any]:
    return {"direction": direction, "kind": kind, "requested_kind": requested_kind, "peer": peer, "phase": phase,
            "answered": answered, "reason": reason}


def test_the_entity_exists_with_the_agents_capability_only() -> None:
    entity = _entity(_entry({"intercom_calls": True}))
    assert entity.unique_id == "c300x-0123456789ab_intercom_call"
    assert entity.translation_key == "intercom_call"
    assert entity.event_types == TYPES
    assert entity.device_class is None and entity.should_poll is False
    for capabilities in ({}, {"calls": True, "outdoor_units": True, "stair_light": True}):
        added: list[Any] = []
        asyncio.run(event_setup(SimpleNamespace(), _entry(capabilities), added.extend))  # type: ignore[arg-type]
        assert not any(isinstance(item, C300XIntercomCallEventEntity) for item in added), capabilities


def test_an_incoming_call_that_is_answered() -> None:
    """Unit 12 calls: the caller is named later, the station answers, the call ends."""

    entity = _entity(_entry({"intercom_calls": True}))
    _send(entity, **_call("ringing", "incoming", None))
    _send(entity, **_call("ringing", "incoming", "12", update=True))
    _send(entity, **_call("answered", "incoming", "12", answered=True))
    _send(entity, **_call("ended", "incoming", "12", answered=True, reason="end_frame"))
    assert entity.fired == [
        ("incoming", _attributes("incoming", "internal", None, "ringing", False)),
        ("peer_identified", _attributes("incoming", "internal", "12", "ringing", False)),
        ("answered", _attributes("incoming", "internal", "12", "answered", True)),
        ("ended", _attributes("incoming", "internal", "12", "ended", True, "end_frame")),
    ]


def test_an_outgoing_call_nobody_answers() -> None:
    """The display's frame was seen (kind and peer), or only the station's call state."""

    entity = _entity(_entry({"intercom_calls": True}))
    _send(entity, **_call("ringing", "outgoing", "12"))
    _send(entity, **_call("ended", "outgoing", "12", reason="station_idle"))
    _send(entity, **_call("ringing", "outgoing", None, kind=None))
    _send(entity, **_call("answered", "outgoing", None, kind=None, answered=True))
    _send(entity, **_call("answered", "outgoing", "13", kind=None, answered=True, update=True))
    _send(entity, **_call("ended", "outgoing", "13", kind=None, answered=True, reason="timeout"))
    assert entity.fired == [
        ("outgoing", _attributes("outgoing", "internal", "12", "ringing", False)),
        ("ended", _attributes("outgoing", "internal", "12", "ended", False, "station_idle")),
        ("outgoing", _attributes("outgoing", None, None, "ringing", False)),
        ("answered", _attributes("outgoing", None, None, "answered", True)),
        ("peer_identified", _attributes("outgoing", None, "13", "answered", True)),
        ("ended", _attributes("outgoing", None, "13", "ended", True, "timeout")),
    ]


def test_an_external_call_the_station_placed_as_an_internal_one() -> None:
    """No apartment interface took the external call to 18#2: it rang as an internal call."""

    entity = _entity(_entry({"intercom_calls": True}))
    _send(entity, **_call("ringing", "outgoing", "18#2", kind="external", requested_kind=None))
    _send(entity, **_call("answered", "outgoing", "18#2", answered=True, requested_kind="external"))
    _send(entity, **_call("ended", "outgoing", "18#2", answered=True, requested_kind="external", reason="end_frame"))
    # An apartment interface took it; an incoming caller on the public riser.
    _send(entity, **_call("ended", "outgoing", "18#2", kind="external", reason="end_frame"))
    _send(entity, **_call("ringing", "incoming", "13#2", kind="external", update=True))
    assert entity.fired == [
        ("outgoing", _attributes("outgoing", "external", "18#2", "ringing", False)),
        ("answered", _attributes("outgoing", "internal", "18#2", "answered", True, requested_kind="external")),
        ("ended", _attributes("outgoing", "internal", "18#2", "ended", True, "end_frame", "external")),
        ("ended", _attributes("outgoing", "external", "18#2", "ended", False, "end_frame")),
        ("peer_identified", _attributes("incoming", "external", "13#2", "ringing", False)),
    ]
    # A request is reported only for a call that ran otherwise.
    for kind, requested in (("external", "external"), ("internal", "general"), ("internal", 7)):
        _, attributes = intercom_call_event({"data": _call("ringing", "outgoing", "18", kind=kind,
                                                           requested_kind=requested)})
        assert attributes["requested_kind"] is None, (kind, requested)
    for peer in ("18#", "#2", "18#2#2", "18#123"):
        assert intercom_call_event({"data": _call("ringing", "outgoing", peer)})[1]["peer"] is None, peer


def test_other_events_other_stations_and_malformed_events_fire_nothing() -> None:
    entity = _entity(_entry({"intercom_calls": True}))
    _send(entity, entry_id="entry-2", **_call("ringing", "incoming", None))
    _send(entity, key="station_call_state", code=5, state="calling")
    _send(entity, key="doorbell_pressed", **_call("ringing", "incoming", None))
    _send(entity, **_call("bogus", "incoming", None))
    _send(entity, **_call("ringing", "sideways", None))
    _send(entity, direction="incoming")
    entity._agent_event(SimpleNamespace(data={"event_type": "intercom_call", "entry_id": "entry-1", "data": "x"}))
    entity._agent_event(SimpleNamespace(data={"event_type": "intercom_call", "entry_id": "entry-1"}))
    assert entity.fired == []
    # Unknown values of a well-formed call are dropped, not passed on.
    assert intercom_call_event({"data": _call("ended", "incoming", "12; DROP", kind="video", answered="yes",
                                              update=True, reason="because")}) == (
        "ended", _attributes("incoming", None, None, "ended", False))
    assert intercom_call_event({"data": _call("ringing", "incoming", "12", reason="timeout")}) == (
        "incoming", _attributes("incoming", "internal", "12", "ringing", False))


@pytest.mark.parametrize("value", [[], {}], ids=["list", "object"])
@pytest.mark.parametrize("field", ["direction", "phase", "kind", "reason"])
def test_non_string_intercom_fields(value: object, field: str) -> None:
    entity = _entity(_entry({"intercom_calls": True}))
    payload = _call("ended", "incoming", "18", kind="external", answered=True, reason="station_idle")
    _send(entity, **{**payload, field: value})
    if field in {"direction", "phase"}:
        assert entity.fired == []
    else:
        (event_type, attributes), = entity.fired
        assert event_type == "ended" and attributes[field] is None
        assert attributes["peer"] == "18" and attributes["answered"] is True


def test_an_intercom_call_fires_no_other_station_event() -> None:
    entry = _entry({"intercom_calls": True, "stair_light": True})
    added: list[Any] = []
    asyncio.run(event_setup(SimpleNamespace(), entry, added.extend))  # type: ignore[arg-type]
    for item in added:
        item.fired = []
        item._agent_event(SimpleNamespace(data={
            "event_type": "intercom_call", "entry_id": "entry-1", "data": _call("ringing", "incoming", None)}))
    assert [(type(item), len(item.fired)) for item in added] == [
        (C300XStairLightEventEntity, 0), (C300XIntercomCallEventEntity, 1)]


def test_every_language_names_the_entity_its_events_and_attributes() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["event"]["intercom_call"]["default"].startswith("mdi:")
    english = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))["entity"]["event"]["intercom_call"]
    names: set[str] = set()
    for path in sorted((COMPONENT / "translations").glob("*.json")):
        entity = json.loads(path.read_text(encoding="utf-8"))["entity"]["event"]["intercom_call"]
        names.add(entity["name"])
        attributes = entity["state_attributes"]
        assert list(attributes["event_type"]["state"]) == TYPES, path.name
        assert list(attributes) == list(english["state_attributes"]), path.name
        for attribute, text in attributes.items():
            assert list(text.get("state", {})) == list(english["state_attributes"][attribute].get("state", {}))
            assert all(text.get("state", {}).values()), (path.name, attribute)
    assert len(names) == 5 and english["name"] == "Intercom call"
