"""Simulate local panel confirmations and Alarmo acknowledgements."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x.panel_access import ACCESS, ALARMO, Access
from custom_components.bticino_c300x.smart_home import _text

ALARM = "alarm_control_panel.demo"


def session(state, *, allowed=True, alarmo=True):
    key = state.entity_id
    item = SimpleNamespace(entity_id=key, _ready_to_arm_modes=["armed_away"])
    hass = SimpleNamespace(
        states={key: state},
        async_create_task=asyncio.create_task,
        services=SimpleNamespace(async_call=AsyncMock()),
        bus=Mock(),
        data={"alarmo": {"areas": {"demo": item}}}
        if state.domain == "alarm_control_panel"
        else {},
    )
    access = Access(
        hass, {ACCESS: [key] if allowed else [], ALARMO: alarmo}, asyncio.Event()
    )
    access.select(key)
    access.rows(_text)
    return access


def submit(a, action, flags=0, code=""):
    async def run():
        a.perform(f"A {a.token} {action} {flags} {code}")
        await asyncio.sleep(0)

    asyncio.run(run())


def test_security_off_by_default():
    for state, action in (
        (State("lock.demo", "locked"), "unlock"),
        (State(ALARM, "armed_home"), "disarm"),
    ):
        a = session(state, allowed=False)
        submit(a, action)
        a.hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "flag"),
    [("home", 1), ("away", 2), ("night", 4), ("custom", 16), ("vacation", 32)],
)
def test_mode_routing(mode, flag):
    state = State(
        ALARM, "disarmed", {"supported_features": flag, "code_arm_required": False}
    )
    a = session(state)
    submit(a, mode, 3)
    domain, service, data = a.hass.services.async_call.await_args.args
    assert (domain, service, data["mode"]) == ("alarmo", "arm", mode)
    assert data["force"] and data["skip_delay"]
    assert data["context_id"] == a.context
    generic = session(state, alarmo=False)
    submit(generic, mode, 3)
    generic.hass.services.async_call.assert_not_called()
    submit(generic, mode)
    suffix = "custom_bypass" if mode == "custom" else mode
    generic.hass.services.async_call.assert_awaited_once_with(
        "alarm_control_panel",
        "alarm_arm_" + suffix,
        {"entity_id": ALARM},
        blocking=True,
    )


def test_reject_outdated_or_incorrect_action():
    a = session(State(ALARM, "armed_night", {"code_format": "number"}))
    for action, flags, code in (
        ("home", 0, "12"),
        ("disarm", 1, "12"),
        ("disarm", 0, ""),
        ("disarm", 0, "A"),
        ("disarm", 0, "1" * 33),
    ):
        submit(a, action, flags, code)
    old = a.token
    a.hass.states[ALARM] = State(ALARM, "pending", {"code_format": "number"})
    submit(a, "disarm", 0, "123")
    a.rows(_text)
    a.perform(f"A {old} disarm 0 123")
    a.hass.services.async_call.assert_not_called()
    submit(a, "disarm", 0, "0012")
    submit(a, "disarm", 0, "0012")
    a.hass.services.async_call.assert_awaited_once()
    assert a.hass.services.async_call.await_args.args[2]["code"] == "0012"
    assert b"0012" not in a.rows(_text)
    a.select(None)
    assert a.hass.bus.async_listen.return_value.call_count == 3
    assert a.rows(_text) == b"&-\n"


def test_area_event_and_countdown():
    a = session(State(ALARM, "arming", {"bypassed_sensors": ["binary_sensor.test"]}))
    a.item.expiration = dt.utcnow() + timedelta(seconds=30)
    a.hass.states["binary_sensor.test"] = State(
        "binary_sensor.test", "on", {"friendly_name": "Hall"}
    )
    rows = a.rows(_text)
    assert b"\t2\t30\t" in rows and b":B0\tHall" in rows
    submit(a, "skip")
    a.hass.services.async_call.assert_awaited_once_with(
        "alarmo", "skip_delay", {"entity_id": ALARM}, blocking=True
    )
    a.rows(_text)
    submit(a, "disarm")
    event = SimpleNamespace(
        event_type="alarmo_failed_to_arm",
        data={"entity_id": ALARM, "reason": "invalid_code", "context_id": -1},
    )
    a.event(event)
    assert b"Invalid code" not in a.rows(_text)
    event.data["context_id"] = a.context
    a.event(event)
    assert b"Invalid code" in a.rows(_text)


def test_lock_code_and_open_feature(caplog):
    a = session(State("lock.demo", "locked", {"code_format": "text"}))
    submit(a, "open", 0, "test phrase")
    submit(a, "unlock")
    a.hass.services.async_call.assert_not_called()
    a.hass.services.async_call.side_effect = ValueError("test phrase")
    submit(a, "unlock", 0, "test phrase")
    assert a.hass.services.async_call.await_args.args == (
        "lock",
        "unlock",
        {"entity_id": "lock.demo", "code": "test phrase"},
    )
    assert b"Request failed" in a.rows(_text)
    assert "test phrase" not in caplog.text


@pytest.mark.parametrize("pattern", [r"^\d{4}$", "[0-9]+", r"\d{4,8}"])
def test_lock_pin_patterns(pattern):
    a = session(State("lock.demo", "locked", {"code_format": pattern}))
    assert b"unlock1" in a.rows(_text)
    submit(a, "unlock", code="abcd")
    a.hass.services.async_call.assert_not_called()
    submit(a, "unlock", code="0042")
    assert a.hass.services.async_call.await_args.args[2]["code"] == "0042"


def test_countdown_only_rebases_on_change(monkeypatch):
    now = dt.utcnow()
    monkeypatch.setattr(dt, "utcnow", lambda: now)
    a = session(State(ALARM, "pending"))
    a.item.expiration = now + timedelta(seconds=30)
    first = a.rows(_text)
    now += timedelta(seconds=3)
    assert a.rows(_text) == first
    a.item.expiration += timedelta(seconds=5)
    assert b"\t32\t" in a.rows(_text)
    now += timedelta(seconds=33)
    assert b"\t0\t" in a.rows(_text)


def test_language_follows_ha_and_preserves_service_keys():
    from custom_components.bticino_c300x.panel_language import german
    from custom_components.bticino_c300x.smart_home import detail_rows, tile

    state = State(
        ALARM,
        "armed_home",
        {"friendly_name": "Home", "open_sensors": ["binary_sensor.window"]},
    )
    a = session(state)
    a.hass.config = SimpleNamespace(language="de-DE")
    assert german(a.hass)
    message = tile(40, ALARM, state, de=True)
    assert b"\tHome\t" in message and b"Aktiviert (Zuhause)" in message
    assert b"Offene Sensoren: 1" in message and b"\tarmed_home\t" in message
    assert b":O0\t" in a.rows(_text, de=True)
    assert b"disarm0" in a.rows(_text, de=True)
    a.hass.config.language = "en"
    assert not german(a.hass)
    assert b":O0\t" in a.rows(_text)
    light = State("light.table", "on", {"supported_color_modes": ["rgb"]})
    en, de = detail_rows(light), detail_rows(light, de=True)
    assert b"\tRed\t" in en and b"\tRot\t" in de
    assert [s.split(b"\t")[0] for s in en.splitlines()] == [
        s.split(b"\t")[0] for s in de.splitlines()
    ]


def test_alarm_navigation_with_all_room_slots():
    from custom_components.bticino_c300x.panel_pages import ALARM as ALARM_PAGE
    from custom_components.bticino_c300x.panel_pages import (
        ORDER,
        ROOMS,
        navigation,
    )

    mapping = {0: "sensor.x", 64: ALARM}
    tabs, labels, _ = navigation(
        {
            ORDER: ["alarm"],
            ROOMS: [{"name": f"Room {i}", "entities": ["sensor.y"]} for i in range(5)],
        },
        mapping,
    )
    assert tabs == [ALARM_PAGE, 0, 4, 7, 8, 9, 10, 11]
    assert mapping[80] == "alarm_control_panel.demo" and mapping[176] == "sensor.y"
    assert "~B\tsofa\tRoom 4" in labels


@pytest.mark.parametrize("master", [False, True])
def test_open_contacts_before_arming(master):
    a = session(
        State(ALARM, "disarmed", {"supported_features": 7, "open_sensors": {}}),
        allowed=False,
    )
    area = a.item
    area.area_id = "one"
    data = a.hass.data["alarmo"]
    data["areas"]["two"] = SimpleNamespace(area_id="two")
    if master:
        data["master"] = SimpleNamespace(entity_id=ALARM)
        area.entity_id = "alarm_control_panel.one"
    window = "binary_sensor.window"
    a.hass.states[window] = State(window, "on", {"friendly_name": "Kitchen"})

    def validate(area_id, target, *, use_delay):
        assert not use_delay
        active = {"binary_sensor.motion": "on"}
        if target != "armed_home":
            active[window if area_id == "one" else "binary_sensor.gate"] = "on"
        return active, []

    handler = SimpleNamespace(
        validate_arming_event=validate,
        _config={"binary_sensor.motion": {"type": "motion"}},
    )
    data["sensor_handler"] = handler
    rows = a.rows(_text)
    assert rows.count(b":O6\tKitchen") == 1
    assert (b":O6\tbinary_sensor.gate" in rows) == master
    assert b"motion" not in rows
    handler.validate_arming_event = lambda *args, **kwargs: ({}, [])
    assert b"Keine offenen Sensoren" in a.rows(_text, de=True)
    a.hass.services.async_call.assert_not_called()
    a.select(None)
    assert a.rows(_text) == b"&-\n"


def test_alarmo_attribute_fallback_on_validation_error():
    a = session(
        State(
            ALARM,
            "disarmed",
            {"supported_features": 3, "open_sensors": {"binary_sensor.test": "on"}},
        )
    )
    a.item.area_id = "one"
    a.hass.data["alarmo"]["sensor_handler"] = SimpleNamespace(
        validate_arming_event=Mock(side_effect=TypeError)
    )
    assert b":O0\tbinary_sensor.test" in a.rows(_text)


def test_alarmo_area_capabilities_and_invalid_readiness():
    a = session(
        State(
            ALARM,
            "disarmed",
            {
                "supported_features": 7,
                "bypassed_sensors": ["binary_sensor.door", "binary_sensor.other"],
            },
        )
    )
    a.item.area_id = "one"
    a.item.supported_features = 2
    a.item._ready_to_arm_modes = False
    check = Mock(return_value=({"binary_sensor.door": "on"}, []))
    a.hass.data["alarmo"]["sensor_handler"] = SimpleNamespace(
        validate_arming_event=check
    )
    rows = a.rows(_text)
    check.assert_called_once_with("one", "armed_away", use_delay=False)
    assert b":O2\tbinary_sensor.door" in rows and rows.count(b"binary_sensor.door") == 1
    assert b":B0\tbinary_sensor.other" in rows
    a.hass.states[ALARM] = State(ALARM, "unavailable")
    assert a.rows(_text) == b"&-\n" and a.token is None


def test_ha_labels_use_entity_then_device_class_then_domain(monkeypatch):
    from custom_components.bticino_c300x import panel_language as language
    from custom_components.bticino_c300x.smart_home import detail_rows, tile

    hass = Mock(spec=language.HomeAssistant)
    hass.config = SimpleNamespace(language="de")
    entry = SimpleNamespace(platform="example", translation_key="mode")
    monkeypatch.setattr(
        language.er, "async_get", lambda _: SimpleNamespace(async_get=lambda _: entry)
    )
    labels = {
        "component.example.entity.select.mode.state.heat_low": "Heizstufe eins",
        "component.select.entity_component._.state.heat_low": "Heizen",
        "component.binary_sensor.entity_component.door.state.off": "Geschlossen",
        "component.binary_sensor.entity_component._.state.off": "Aus",
        "component.climate.entity_component._.state.heat": "Heizbetrieb",
        "component.climate.entity_component._.state_attributes.hvac_action.state.idle": "Wartet",
        "component.alarm_control_panel.entity_component._.state.disarmed": "Deaktiviert",
    }

    def cached(_, lang, category, provider):
        assert lang == "de"
        return {
            key: value
            for key, value in labels.items()
            if key.startswith(f"component.{provider}.{category}.")
        }

    monkeypatch.setattr(language, "async_get_cached_translations", cached)
    for state, expected in (
        (State(ALARM, "disarmed"), "Deaktiviert"),
        (State("binary_sensor.door", "off", {"device_class": "door"}), "Geschlossen"),
        (State("binary_sensor.other", "off"), "Aus"),
        (State("select.mode", "heat_low", {"options": ["heat_low"]}), "Heizstufe eins"),
    ):
        fields = (
            tile(0, state.entity_id, state, de=True, hass=hass).decode().split("\t")
        )
        assert fields[4] == fields[6] == expected
        assert fields[11] == state.state
    assert b"Auswahl / Heizstufe eins" in detail_rows(state, de=True, hass=hass)
    climate = State(
        "climate.test",
        "heat",
        {"hvac_modes": ["heat"], "hvac_action": "idle", "current_temperature": 21},
    )
    fields = (
        tile(0, climate.entity_id, climate, de=True, hass=hass).decode().split("\t")
    )
    assert fields[4:8] == ["21", fields[5], "Wartet", "Heizbetrieb"]
    assert b"Modus / Heizbetrieb" in detail_rows(climate, de=True, hass=hass)
    assert (
        detail_rows(climate).split(b"\t")[0]
        == detail_rows(climate, de=True, hass=hass).split(b"\t")[0]
    )


@pytest.mark.parametrize("alarmo", [True, False])
def test_filtered_modes_checked_on_display_and_confirmation(alarmo):
    state = State(
        ALARM, "disarmed", {"supported_features": 7, "code_arm_required": False}
    )
    access = session(state, alarmo=alarmo)
    access.select(ALARM, modes=["armed_away", "armed_vacation", "disarmed"])
    assert access.rows(_text).split(b"\t")[2] == b"away0"
    submit(access, "home")
    access.hass.services.async_call.assert_not_called()
    submit(access, "away")
    access.hass.services.async_call.assert_awaited_once()
    readonly = session(state, allowed=False, alarmo=alarmo)
    readonly.select(ALARM, modes=["armed_away"])
    assert readonly.rows(_text).split(b"\t")[2] == b"-"
    submit(readonly, "away")
    readonly.hass.services.async_call.assert_not_called()


def test_filtered_disarm_keeps_pin_check():
    access = session(State(ALARM, "armed_home", {"code_format": "number"}))
    access.select(ALARM, modes=["armed_away"])
    assert access.rows(_text).split(b"\t")[2] == b"-"
    access.select(ALARM, modes=["disarmed"])
    assert access.rows(_text).split(b"\t")[2] == b"disarm1"
    submit(access, "disarm")
    access.hass.services.async_call.assert_not_called()


def test_alarmo_updates_apply_to_selected_entity_and_context():
    a = session(State(ALARM, "disarmed", {"supported_features": 2}))
    a.hass.data["alarmo"]["coordinator"] = SimpleNamespace(
        store=SimpleNamespace(config=SimpleNamespace(code_format="text"))
    )
    a.select(ALARM, modes=["armed_away"])
    assert a.rows(_text).split(b"\t")[2] == b"away2"
    ready = SimpleNamespace(
        event_type="alarmo_ready_to_arm_modes_updated",
        data={"entity_id": "alarm_control_panel.other"},
    )
    a.event(ready)
    assert not a.changed.is_set()
    ready.data["entity_id"] = ALARM
    a.event(ready)
    assert a.changed.is_set()
    submit(a, "away", code="valid text")
    a.blocked = ["binary_sensor.window"]
    a.event(
        SimpleNamespace(
            event_type="alarmo_command_success",
            data={"entity_id": ALARM, "context_id": a.context},
        )
    )
    assert a.blocked == [] and a.notice == "-" and a.context is None


def test_alarm_shortcuts_follow_switch_state_and_never_repeat_scripts():
    from custom_components.bticino_c300x.panel_access import shortcut_action

    hass = SimpleNamespace(states={})
    assert shortcut_action(hass, "switch.hall") is None
    for current, expected in (("on", "turn_off"), ("off", "turn_on")):
        hass.states["switch.hall"] = State(
            "switch.hall", current, {"friendly_name": "Hall"}
        )
        assert shortcut_action(hass, "switch.hall") == ("Hall", "switch", expected)
    for key in ("switch.hall", "input_boolean.test"):
        hass.states[key] = State(key, "unknown")
        assert shortcut_action(hass, key) is None
    hass.states["script.test"] = State("script.test", "on")
    assert shortcut_action(hass, "script.test") is None
