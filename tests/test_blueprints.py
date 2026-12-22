from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "blueprints" / "automation" / "bticino_c300x"
PACKAGED_BLUEPRINT_DIR = (
    ROOT
    / "custom_components"
    / "bticino_c300x"
    / "blueprints"
    / "automation"
    / "bticino_c300x"
)


class BlueprintLoader(yaml.SafeLoader):
    """YAML loader that accepts Home Assistant blueprint tags."""


def _construct_ha_tag(
    loader: BlueprintLoader, _tag_suffix: str, node: yaml.Node
) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return None


BlueprintLoader.add_multi_constructor("!", _construct_ha_tag)


def _blueprint(filename: str) -> dict[str, Any]:
    return yaml.load(
        (BLUEPRINT_DIR / filename).read_text(encoding="utf-8"),
        Loader=BlueprintLoader,
    )


def _alert_steps(data: dict[str, Any]) -> list[Any]:
    """The steps of a phone alert: its variables and one round of the alert.

    The round repeats while a quick reply of it could not be said and its
    call still rings.
    """

    variables, *before_ring, loop = data["action"]
    if "ring_actions" in variables["variables"]:
        assert len(before_ring) == 1
        assert before_ring[0]["then"][0]["data"]["data"]["tag"] == "{{ active_tag }}"
    else:
        assert not before_ring
    assert set(loop) == {"repeat"}
    assert loop["repeat"]["until"] == [
        {"condition": "template", "value_template": "{{ reply_failed_round != repeat.index }}"},
    ]
    return [variables, *loop["repeat"]["sequence"]]


def _steps_below(node: Any) -> list[dict[str, Any]]:
    """Every step of a script, also those inside its choose, if and repeat."""

    if isinstance(node, list):
        return [step for item in node for step in _steps_below(item)]
    if not isinstance(node, dict):
        return []
    return [node, *(step for value in node.values() for step in _steps_below(value))]


@pytest.mark.parametrize("filename", ["doorbell_call_android.yaml", "doorbell_call_ios.yaml"])
def test_a_failed_quick_reply_repeats_the_alert_only_for_a_call_that_still_rings(filename: str) -> None:
    """Runs in tests/test_blueprint_quick_replies.py; here the one place that decides it."""

    steps = _steps_below(_alert_steps(_blueprint(filename)))
    reply = next(step for step in steps if step.get("service") == "bticino_c300x.reply_to_call")
    assert reply["continue_on_error"] is True and reply["response_variable"] == "reply_result"
    waits = [step for step in steps if "wait_template" in step]
    assert len(waits) == 1
    # A said reply, or a call the station camera no longer names as ringing, ends
    # the wait; the wait is bounded, so the round always ends.
    assert " ".join(waits[0]["wait_template"].split()) == (
        "{{ reply_result is not none or (camera_entity != ''"
        " and states(camera_entity) not in ['unknown', 'unavailable']"
        " and (state_attr(camera_entity, 'call_id') != call_id"
        " or state_attr(camera_entity, 'call_state') != 'ringing')) }}"
    )
    assert waits[0]["timeout"] == 2 and waits[0]["continue_on_timeout"] is True
    failed = [step["variables"] for step in steps if "reply_failed_round" in step.get("variables", {})]
    assert failed[-1] == {"reply_failed_round": "{{ 0 if wait.completed else repeat.index }}"}
    assert [variables["reply_failed_round"] for variables in failed[:-1]] == [0]


# Call actions name the unit and the call they belong to.
CALL_TARGET = {"entity_id": "{{ doorbell_event }}"}
CALL_DATA = {"call_id": "{{ call_id }}"}
# A hang-up after the call ended has nothing to do and must not fail the run.
HANGUP = {
    "service": "bticino_c300x.hangup_call", "continue_on_error": True,
    "target": CALL_TARGET, "data": CALL_DATA,
}


class _DoorOpenedTrigger:
    """The wait trigger on the station's Door events; its template runs in
    test_the_phone_alert_stops_when_a_door_of_the_station_opens."""

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, dict) and set(other) == {"id", "platform", "value_template"}
            and other["id"] == "door_unlock" and other["platform"] == "template"
            and "door_events" in other["value_template"]
        )


DOOR_OPENED_TRIGGER = _DoorOpenedTrigger()


def test_blueprints_are_valid_automation_blueprints() -> None:
    expected = {
        "calendar_display_reminder.yaml",
        "doorbell_notification.yaml",
        "doorbell_call_android.yaml",
        "doorbell_call_ios.yaml",
        "ring_capture.yaml",
        "auto_reply.yaml",
        "visitor_description_announcement.yaml",
    }

    assert {path.name for path in BLUEPRINT_DIR.glob("*.yaml")} == expected
    for filename in expected:
        data = _blueprint(filename)
        assert data["blueprint"]["domain"] == "automation"
        assert data["blueprint"]["source_url"].endswith(filename)
        assert data["mode"] in {"restart", "single", "queued", "parallel"}


def test_packaged_blueprints_match_repo_blueprints() -> None:
    repo_files = {path.name for path in BLUEPRINT_DIR.glob("*.yaml")}
    package_files = {path.name for path in PACKAGED_BLUEPRINT_DIR.glob("*.yaml")}

    assert package_files == repo_files
    for filename in repo_files:
        assert (PACKAGED_BLUEPRINT_DIR / filename).read_text(
            encoding="utf-8"
        ) == (BLUEPRINT_DIR / filename).read_text(encoding="utf-8")


def test_calendar_blueprint_ha_schema_inputs_and_templates(tmp_path: Path) -> None:
    import asyncio

    from homeassistant.components.blueprint import BLUEPRINT_SCHEMA
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.template import Template
    from homeassistant.util import yaml as ha_yaml

    async def run() -> None:
        source = ha_yaml.load_yaml(str(BLUEPRINT_DIR / "calendar_display_reminder.yaml"))
        validated = BLUEPRINT_SCHEMA(source)
        inputs = {key: item["default"] for key, item in validated["blueprint"]["input"].items() if "default" in item}
        inputs.update(calendar="calendar.home", station="device")
        rendered = ha_yaml.substitute(source, inputs)
        assert cv.time_period(rendered["trigger"][0]["offset"]).total_seconds() == -900
        assert rendered["mode"] == "queued"
        hass = HomeAssistant(str(tmp_path))
        try:
            variables = {"trigger": {"entity_id": "calendar.home", "calendar_event": {"summary": "Visit", "start": "2026-11-10T12:00:00+00:00"}}}
            for key, value in rendered["variables"].items():
                variables[key] = Template(value, hass).async_render(variables) if isinstance(value, str) else value
            assert variables["panel_message"] is False
            assert rendered["action"][0]["target"] == {"device_id": "device"}
            data = {key: Template(value, hass).async_render(variables) if isinstance(value, str) else value for key, value in rendered["action"][0]["data"].items()}
            from custom_components.bticino_c300x.display_notifications import (
                SHOW_SCHEMA,
            )
            checked = SHOW_SCHEMA(data)
            assert checked["wake_duration"] == 0
            assert len(checked["notification_id"]) == 64
            assert checked["title"] == "Visit"
            assert "12:00" in checked["message"]
            # Optional: the same reminder as one line in an open Smart Home panel.
            panel = rendered["action"][1]
            assert panel["if"][0]["value_template"] == "{{ panel_message }}"
            step = panel["then"][0]
            assert step["action"] == "bticino_c300x.panel_message"
            assert step["continue_on_error"] is True and step["target"] == {"device_id": "device"}
            assert "wake" not in step["data"]
            for event, line in (
                ({"summary": "Visit", "start": "2026-11-10T12:00:00+00:00"}, "Visit"),
                ({"summary": "Holiday\nat home " + "x" * 60, "start": "2026-11-10", "all_day": True}, "Holiday at home"),
            ):
                message = Template(step["data"]["message"], hass).async_render({"trigger": {"calendar_event": event}})
                assert line in message and len(message) <= 48 and "\n" not in message
            assert ":" in Template(step["data"]["message"], hass).async_render(variables)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


DOORBELL_BLUEPRINTS = (
    "auto_reply.yaml",
    "doorbell_notification.yaml",
    "doorbell_call_android.yaml",
    "doorbell_call_ios.yaml",
    "ring_capture.yaml",
)


def test_doorbell_blueprints_trigger_on_a_doorbell_event_entity() -> None:
    """A ring blueprint reacts to the doorbell event of one outdoor unit.

    The unit's event fires once per call, with its call id; the station's ring
    event has the same shape and is the faster choice (docs/blueprints.md).
    """

    for filename in DOORBELL_BLUEPRINTS:
        data = _blueprint(filename)
        inputs = data["blueprint"]["input"]
        assert list(inputs)[:2] == ["station", "entrance"]
        assert inputs["entrance"]["default"] == []
        assert "c300x_device" not in data["blueprint"]["input"], filename
        assert "entry_id" not in data["blueprint"]["input"], filename
        # Restoring the entity after a restart is no ring.
        assert data["trigger"] == [
            {"trigger": "event.received", "target": {"device_id": key}, "options": {"event_type": "ring"}}
            for key in ("station", "entrance")
        ], filename
        variables = data["variables"]
        assert variables["call_id"] == "{{ trigger.to_state.attributes.call_id | default('', true) if trigger.to_state else '' }}"
        assert variables["entry_id"] == "{{ config_entry_id(doorbell_event) or '' }}"
        if filename not in ("ring_capture.yaml", "auto_reply.yaml"):
            assert variables["camera_entity"] == "{{ state_attr(doorbell_event, 'camera_entity_id') or '' }}"
        condition = "entry_id not in ['', none] and call_id not in ['', none]"
        if filename in ("ring_capture.yaml", "auto_reply.yaml"):
            condition += " and press_seq | int(0) > 0"
            assert "trigger.to_state.attributes.press_seq" in variables["press_seq"]
            action = next(step for step in data["action"] if "service" in step)
            assert action["data"]["press_seq"] == "{{ press_seq | int(0) }}"
            assert action["target"] == CALL_TARGET
        assert data["condition"][0] == {
            "condition": "template", "value_template": "{{ " + condition + " }}",
        }, filename
        assert "event_camera_entity" not in str(data), filename
        assert "bticino_c300x_agent_event_received" not in str(data["trigger"]), filename


def test_doorbell_blueprints_find_the_station_sensors_through_the_unit() -> None:
    for filename in ("doorbell_call_android.yaml", "doorbell_call_ios.yaml",
                     "ring_capture.yaml", "auto_reply.yaml"):
        variables = _blueprint(filename)["variables"]
        assert variables["doorbell_device"] == "{{ device_id(doorbell_event) }}"
        assert variables["c300x_device"] == "{{ device_attr(doorbell_device, 'via_device_id') or doorbell_device }}"
        assert "device_entities(c300x_device)" in variables["c300x_entities"]


@pytest.mark.parametrize("filename", DOORBELL_BLUEPRINTS)
def test_doorbell_blueprint_condition_needs_a_station_and_a_call(tmp_path: Path, filename: str) -> None:
    # Evaluated like Home Assistant does: a template condition passes only when
    # it renders "true", not when it renders some other truthy text.
    import asyncio

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.condition import async_template
    from homeassistant.helpers.template import Template

    async def run() -> None:
        hass = HomeAssistant(str(tmp_path))
        try:
            template = Template(_blueprint(filename)["condition"][0]["value_template"], hass)
            for entry_id, call_id, expected in (
                ("01JENTRY", "0badc0de-7", True), ("", "0badc0de-7", False),
                ("01JENTRY", "", False), (None, "0badc0de-7", False), ("01JENTRY", None, False),
            ):
                variables = {"entry_id": entry_id, "call_id": call_id, "press_seq": 1}
                assert async_template(hass, template, variables, trace_result=False) is expected, variables
            if filename in ("ring_capture.yaml", "auto_reply.yaml"):
                assert not async_template(hass, template, {
                    "entry_id": "01JENTRY", "call_id": "0badc0de-7", "press_seq": 0,
                }, trace_result=False)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("filename", ["doorbell_call_android.yaml", "doorbell_call_ios.yaml"])
def test_notification_answer_url_binds_camera_event_call_and_press(tmp_path: Path, filename: str) -> None:
    import asyncio

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.template import Template

    async def run() -> None:
        hass = HomeAssistant(str(tmp_path))
        try:
            definitions = _blueprint(filename)["variables"]
            template = Template(definitions["answer_dashboard_path"], hass)
            press = Template(definitions["press"], hass)
            path = "/dash?tab=1#door"
            variables = {
                "dashboard_path": path, "camera_entity": "camera.front", "doorbell_event": "event.front",
                "call_id": "aabbccdd-1",
                "press": press.async_render({"trigger": {"to_state": {"attributes": {"press_seq": 2}}}}),
            }
            assert template.async_render(variables) == (
                "/dash?tab=1&c300x_ring_answer=camera.front%3Aevent.front%3Aaabbccdd-1%3A2#door"
            )
            assert template.async_render({**variables, "camera_entity": ""}) == path
            missing = press.async_render({"trigger": {"to_state": {"attributes": {}}}})
            assert template.async_render({**variables, "press": missing}) == path
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("filename", ["doorbell_call_android.yaml", "doorbell_call_ios.yaml"])
def test_phone_alert_accepts_only_ha_or_confirmed_smartphone_routing(tmp_path: Path, filename: str) -> None:
    import asyncio
    from types import SimpleNamespace

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.condition import async_template
    from homeassistant.helpers.template import Template

    from custom_components.bticino_c300x.media_readiness import media_readiness

    async def run() -> None:
        hass = HomeAssistant(str(tmp_path))
        blueprint = _blueprint(filename)
        conditions = [Template(item["value_template"], hass) for item in blueprint["condition"]
                      if "forwarding_entity" in item["value_template"] or "media_readiness_entity" in item["value_template"]]
        assert len(conditions) == 2
        forward, sensor = "select.renamed_forwarding", "sensor.renamed_readiness"
        variables = {"entry_id": "front", "call_id": "call", "forwarding_entity": forward, "media_readiness_entity": sensor}

        def passes(mode, actual, *, reported_mode=None, supported=True, consistent=True,
                   reachable=True, legacy=False, warning=False):
            entry = SimpleNamespace(
                data={"video_enabled": True}, options={"smartphone_ring_ha": not actual},
                runtime_data=SimpleNamespace(
                    capabilities={"doorbell_call": True}, self_test_status={} if warning else {"ok": True},
                    connection_state=SimpleNamespace(available=reachable, event_subscription_last_success_at=True),
                    event_state=SimpleNamespace(smartphone_forwarding_mode=reported_mode or mode),
                    device_user_status={"supported": True, "smartphone_ring_ha_supported": supported,
                                        "smartphone_ring_ha": actual, "routes_consistent": consistent},
                ),
            )
            reading = media_readiness(entry)
            status = reading.pop("status")
            if legacy:
                reading.pop("smartphone_ring_ha")
                reading.pop("forwarding_homeassistant")
            hass.states.async_set(forward, mode, {"state": mode})
            hass.states.async_set(sensor, status, reading)
            return all(async_template(hass, test, variables, trace_result=False) for test in conditions)

        try:
            assert passes("homeassistant", None, supported=False, legacy=True)
            assert passes("enabled", True)
            assert passes("enabled", True, warning=True)
            assert not passes("enabled", False)
            assert not passes("enabled", None)
            assert not passes("enabled", "true")
            assert not passes("enabled", True, supported=False)
            assert not passes("enabled", True, consistent=False)
            assert not passes("enabled", True, legacy=True)
            assert not passes("enabled", True, reported_mode="homeassistant")
            for mode in ("blocked", "unprovisioned", "unknown", "unavailable"):
                assert not passes(mode, True, reported_mode="enabled"), mode
            assert not passes("enabled", True, reachable=False)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_doorbell_notification_offers_the_call_to_the_action() -> None:
    variables = _blueprint("doorbell_notification.yaml")["variables"]

    assert variables["unit_name"] == "{{ trigger.to_state.attributes.unit_name | default('', true) if trigger.to_state else '' }}"
    assert {"call_id", "camera_entity", "unit_name"} <= set(variables)


def test_station_notification_uses_only_the_matching_entrance(tmp_path: Path) -> None:
    import asyncio

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.template import Template

    async def run():
        hass = HomeAssistant(str(tmp_path))
        try:
            steps = _blueprint("doorbell_notification.yaml")["action"]
            wait = Template(steps[1]["wait_template"], hass)
            name = Template(steps[2]["variables"]["unit_name"], hass)
            values = {"entrances": ["event.gate", "event.station"], "call_id": "abc-1", "press": 2, "unit_name": ""}
            hass.states.async_set("event.station", "unknown")
            attrs = {"event_type": "ring", "call_id": "abc-1", "press_seq": 2,
                     "attribution": "caller_frame", "unit_name": "Garden"}
            for change in ({"press_seq": 1}, {"call_id": "abc-2"}, {"attribution": "default_fallback"}, {}):
                hass.states.async_set("event.gate", "now", {**attrs, **change})
                assert wait.async_render(values) is (not change)
                assert name.async_render(values) == ("" if change else "Garden")
            values.update(entrances=[], unit_name="Front")
            assert wait.async_render(values) is True
            assert name.async_render(values) == "Front"
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_android_ring_call_blueprint_opens_dashboard_from_notification() -> None:
    data = _blueprint("doorbell_call_android.yaml")
    inputs = _phone_inputs(data)
    # Only local action-ID initialization precedes the ringing notification.
    assert set(data["action"][0]) == {"variables"}
    action = _alert_steps(data)[1]
    wake_action = _alert_steps(data)[2]
    notify_data = action["data"]["data"]
    templates = "\n".join(condition["value_template"] for condition in data["condition"])
    services = [
        item["service"]
        for item in _alert_steps(data)
        if isinstance(item, dict) and "service" in item
    ]
    answer_sequence = _alert_steps(data)[4]["choose"][0]["sequence"]
    hangup_sequence = _alert_steps(data)[4]["choose"][1]["sequence"]
    answer_services = [
        item["service"]
        for item in answer_sequence
        if isinstance(item, dict) and "service" in item
    ]

    assert "station" in inputs and "entrance" in inputs
    assert "entry_id" not in inputs
    assert "forwarding_entity" not in inputs
    assert "media_readiness_entity" not in inputs
    assert "camera_entity" not in inputs
    assert inputs["notification_channel"]["default"] == "alarm_stream"
    # The channel name is the channel's identity on the phone: a new default would give
    # existing users a second channel without their sound and priority settings.
    assert inputs["active_call_channel"]["default"] == "C300X Call"
    assert inputs["notification_media_stream"]["default"] == "alarm_stream"
    assert "'Home Assistant'" not in data["variables"]["forwarding_entity"]
    assert "'homeassistant' in options and 'blocked' in options" in data["variables"]["forwarding_entity"]
    assert "media_user_ok" in data["variables"]["media_readiness_entity"]
    assert "ring_call_supported" in data["variables"]["media_readiness_entity"]
    assert "this.entity_id" in data["variables"]["action_scope"]
    assert data["action"][0]["variables"]["answer_action"].startswith(
        "{{ 'C300X_ANDROID_RING_ANSWER_'"
    )
    assert data["action"][0]["variables"]["hangup_action"].startswith(
        "{{ 'C300X_ANDROID_RING_HANGUP_'"
    )
    assert "dashboard_path.split('#', 1)" in data["variables"]["answer_dashboard_path"]
    assert "launch_target = camera_entity" in data["variables"]["answer_dashboard_path"]
    assert "'c300x_ring_answer='" in data["variables"]["answer_dashboard_path"]
    assert "launch_target | urlencode" in data["variables"]["answer_dashboard_path"]
    assert "~ fragment" in data["variables"]["answer_dashboard_path"]
    assert wake_action["service"] == "notify_service"
    assert wake_action["data"]["message"] == "command_screen_on"
    assert wake_action["data"]["data"]["command"] == "keep_screen_on"
    assert action["service"] == "notify_service"
    assert notify_data["url"] == "{{ dashboard_path }}"
    assert notify_data["clickAction"] == "{{ dashboard_path }}"
    assert notify_data["entity_id"] == "{{ camera_entity }}"
    assert notify_data["tag"] == "{{ ring_tag }}"
    assert notify_data["channel"] == "{{ notification_channel }}"
    assert notify_data["media_stream"] == "{{ notification_media_stream }}"
    assert notify_data["importance"] == "max"
    assert "push" not in notify_data
    assert notify_data["persistent"] is True
    assert notify_data["sticky"] == "true"
    assert notify_data["actions"] == [
        {"action": "{{ answer_action }}", "title": "{{ answer_title }}"},
        {
            "action": "{{ hangup_action }}",
            "title": "{{ hangup_title }}",
            "destructive": True,
        },
        # Open, or Reply while a quick reply is set: Android shows three buttons.
        {
            "action": "{{ reply_action if reply_actions else 'URI' }}",
            "title": "{{ reply_title if reply_actions else open_title }}",
            "uri": "{{ dashboard_path }}",
        },
    ]
    assert _alert_steps(data)[3]["wait_for_trigger"] == [
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ answer_action }}"},
        },
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ hangup_action }}"},
        },
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ reply_action }}"},
        },
        DOOR_OPENED_TRIGGER,
    ]
    assert services == ["notify_service", "notify_service"]
    assert answer_services[:3] == [
        "notify_service",
        "bticino_c300x.answer_call",
        "notify_service",
    ]
    # A stale answer stops the sequence, so the ring must already be cleared.
    assert answer_sequence[0]["data"]["message"] == "clear_notification"
    assert answer_sequence[0]["data"]["data"]["tag"] == "{{ ring_tag }}"
    assert answer_sequence[1]["target"] == CALL_TARGET
    assert answer_sequence[1]["data"] == CALL_DATA
    assert answer_sequence[2]["data"]["data"]["tag"] == "{{ active_tag }}"
    assert answer_sequence[2]["data"]["data"]["importance"] == "low"
    assert answer_sequence[3]["data"]["message"] == "command_webview"
    assert answer_sequence[3]["data"]["data"]["command"] == "{{ answer_dashboard_path }}"
    assert answer_sequence[4]["wait_for_trigger"] == [
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ hangup_action }}"},
        }
    ]
    assert answer_sequence[5]["then"][0] == HANGUP
    assert hangup_sequence[0] == HANGUP
    assert "homeassistant" in templates
    assert "ready" in templates
    assert "warning" in templates


def _phone_inputs(data):
    inputs = dict(data["blueprint"]["input"])
    for key in ("labels", "replies", "alerts"):
        section = inputs.pop(key)
        assert section["collapsed"] is True
        assert all("default" in field for field in section["input"].values())
        inputs.update(section["input"])
    return inputs


def test_ios_ring_call_blueprint_uses_unique_actions_and_event_entry_id() -> None:
    data = _blueprint("doorbell_call_ios.yaml")
    inputs = _phone_inputs(data)
    notify_data = _alert_steps(data)[1]["data"]["data"]
    wait_triggers = _alert_steps(data)[2]["wait_for_trigger"]
    answer_sequence = _alert_steps(data)[3]["choose"][0]["sequence"]
    hangup_sequence = _alert_steps(data)[3]["choose"][1]["sequence"]
    templates = "\n".join(condition["value_template"] for condition in data["condition"])

    assert "entry_id" not in inputs
    assert inputs["notify_service"]["name"] == "iOS notify service"
    assert "'homeassistant' in options and 'blocked' in options" in data["variables"]["forwarding_entity"]
    assert "media_user_ok" in data["variables"]["media_readiness_entity"]
    assert "this.entity_id" in data["variables"]["action_scope"]
    assert data["action"][0]["variables"]["answer_action"].startswith(
        "{{ 'C300X_IOS_RING_ANSWER_'"
    )
    assert data["action"][0]["variables"]["hangup_action"].startswith(
        "{{ 'C300X_IOS_RING_HANGUP_'"
    )
    assert "dashboard_path.split('#', 1)" in data["variables"]["answer_dashboard_path"]
    assert "launch_target = camera_entity" in data["variables"]["answer_dashboard_path"]
    assert "'c300x_ring_answer='" in data["variables"]["answer_dashboard_path"]
    assert "launch_target | urlencode" in data["variables"]["answer_dashboard_path"]
    assert "~ fragment" in data["variables"]["answer_dashboard_path"]
    assert notify_data["push"]["sound"] == {
        "name": "{{ critical_sound }}",
        "critical": 1,
        "volume": "{{ critical_volume | float(1) }}",
    }
    assert notify_data["push"]["interruption-level"] == "critical"
    # The buttons are a list made in the first step: Answer, Hang up, Open and
    # one per quick reply (test_quick_replies_are_buttons_of_the_phone_alert).
    assert notify_data["actions"] == "{{ ring_actions }}"
    assert "ring_actions" in data["action"][0]["variables"]
    assert wait_triggers == [
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ answer_action }}"},
        },
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ hangup_action }}"},
        },
        *(
            {
                "id": f"quick_reply_{number}",
                "platform": "event",
                "event_type": "mobile_app_notification_action",
                "event_data": {"action": f"{{{{ reply_action ~ '_{number}' }}}}"},
            }
            for number in (1, 2, 3)
        ),
        DOOR_OPENED_TRIGGER,
    ]
    assert answer_sequence[1] == {
        "service": "bticino_c300x.answer_call", "target": CALL_TARGET, "data": CALL_DATA,
    }
    assert answer_sequence[3]["wait_for_trigger"] == [
        {
            "platform": "event",
            "event_type": "mobile_app_notification_action",
            "event_data": {"action": "{{ hangup_action }}"},
        }
    ]
    assert hangup_sequence[0] == HANGUP
    assert "homeassistant" in templates
    assert "ready" in templates
    assert "warning" in templates


def test_ring_capture_blueprint_defaults_to_capture_without_analysis() -> None:
    data = _blueprint("ring_capture.yaml")
    inputs = data["blueprint"]["input"]
    action = data["action"]

    assert "media_readiness_entity" not in inputs
    assert "media_user_ok" in data["variables"]["media_readiness_entity"]
    assert action[0]["response_variable"] == "capture"
    assert action[0]["service"] == "bticino_c300x.capture_doorbell_call"
    assert action[0]["target"] == CALL_TARGET
    assert action[0]["data"]["wav_output_dir"] == "{{ capture_file_dir }}"
    assert "output_path" not in action[0]["data"]
    # The capture action transcribes with the entity of the Speech and AI settings; the text must not deny it.
    description = data["blueprint"]["description"]
    assert "speech-to-text entity" in description and "No transcription" not in description
    phrase = inputs["phrase_decision"]["input"]
    assert phrase["expected_phrase"]["default"] == ""
    assert phrase["unlock_on_match"]["default"] is False


def test_a_ring_during_the_transcription_is_recorded() -> None:
    """The capture action holds its run up to 60 seconds for the transcript; a run must not block the next ring."""

    data = _blueprint("ring_capture.yaml")
    assert data["mode"] == "parallel"
    assert data["max"] > 1


def test_phrase_check_requires_this_press_and_private_capture(tmp_path: Path) -> None:
    import asyncio

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.template import Template

    data = _blueprint("ring_capture.yaml")
    step = data["action"][1]
    action = step["then"][0]
    assert action["service"] == "bticino_c300x.evaluate_ring_analysis"
    assert action["target"] == CALL_TARGET
    assert action["data"] == {
        "expected_phrase": "expected_phrase", "capture_path": "{{ capture.metadata_path }}",
        "decision_path": "decision_path", "unlock_on_match": "unlock_on_match",
    }

    async def run():
        hass = HomeAssistant(str(tmp_path))
        try:
            condition = Template(step["if"][0]["value_template"], hass)
            variables = {"call_id": "call-1", "entry_id": "front", "press_seq": 3, "expected_phrase": "Open"}
            capture = {
                "call_id": "call-1", "entry_id": "front", "press_seq": 3, "capture_id": "a" * 32,
                "capture_mode": "ring", "include_audio": True, "transcript": "Open",
                "metadata_path": "/media/c300x/captures/" + "a" * 32 + "/latest.capture.json",
            }
            assert condition.async_render({**variables, "capture": capture}) is True
            assert condition.async_render({**variables, "expected_phrase": "", "capture": capture}) is False
            for change in ({"call_id": "other"}, {"press_seq": 4}, {"entry_id": "other"}, {"transcript": ""},
                           {"metadata_path": "/media/c300x/latest.capture.json"}, {"capture_id": "b" * 32},
                           {"include_audio": False}, {"capture_mode": "on_demand"}, {"metadata_path": None}):
                assert condition.async_render({**variables, "capture": capture | change}) is False
            del capture["metadata_path"]
            assert condition.async_render({**variables, "capture": capture}) is False
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_ring_call_blueprints_stop_the_phone_ringing_when_the_door_opens() -> None:
    """Letting the visitor in ends the reason to keep ringing. The ring wait has
    to end on the door-unlock event; the timeout branch then clears the
    notification -- without hanging up, which is a separate decision the
    blueprint must not make."""

    for filename, choose_index in (
        ("doorbell_call_android.yaml", 4),
        ("doorbell_call_ios.yaml", 3),
    ):
        data = _blueprint(filename)
        wait_triggers = _alert_steps(data)[choose_index - 1]["wait_for_trigger"]
        door_triggers = [
            trigger for trigger in wait_triggers if trigger.get("id") == "door_unlock"
        ]
        default_sequence = _alert_steps(data)[choose_index]["default"]

        # The Door events of the station's units, whatever opened the door.
        assert door_triggers == [DOOR_OPENED_TRIGGER], filename
        assert "action_received" not in str(data) and "agent_event_received" not in str(data), filename

        # No branch matches a door-unlock trigger, so it lands here.
        assert [step["service"] for step in default_sequence] == [
            "notify_service"
        ], filename
        assert default_sequence[0]["data"]["message"] == "clear_notification"
        assert default_sequence[0]["data"]["data"]["tag"] == "{{ ring_tag }}"

        branch_conditions = [
            branch["conditions"][0]["value_template"]
            for branch in _alert_steps(data)[choose_index]["choose"]
        ]
        assert not any("door_unlock" in condition for condition in branch_conditions), (
            filename
        )
        # The Ring Call keeps running: opening the door does not decide whether
        # someone still wants to talk to the visitor.
        assert "hangup_call" not in str(default_sequence), filename


@pytest.mark.parametrize(("filename", "choose_index"), [("doorbell_call_android.yaml", 4), ("doorbell_call_ios.yaml", 3)])
def test_the_phone_alert_stops_when_a_door_of_the_station_opens(
    tmp_path: Path, filename: str, choose_index: int,
) -> None:
    """Run by Home Assistant: the Door events of the ringing station end the
    wait, whatever opened the door. Another station's door, a reload of a Door
    entity or a Door without an event yet do not; the branches then leave the
    trigger to the default, which clears the alert."""

    import asyncio
    from types import MappingProxyType

    from homeassistant import bootstrap, config_entries, core, loader
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.entity import entity_sources
    from homeassistant.helpers.template import Template
    from homeassistant.helpers.trigger import (
        async_initialize_triggers,
        async_validate_trigger_config,
    )

    blueprint = _blueprint(filename)
    opened_1, opened_2 = "2026-11-26T10:00:00.000+00:00", "2026-11-26T10:05:00.000+00:00"

    async def run() -> None:
        hass = core.HomeAssistant(str(tmp_path))
        try:
            hass.config.skip_pip = True
            loader.async_setup(hass)
            hass.config_entries = config_entries.ConfigEntries(hass, {})
            await bootstrap.async_load_base_functionality(hass)
            registry = er.async_get(hass)
            for entry_id in ("station-1", "station-2"):
                entry = config_entries.ConfigEntry(
                    domain="bticino_c300x", data={}, title=entry_id, source="user", version=1, minor_version=1,
                    options={}, unique_id=None, discovery_keys=MappingProxyType({}), subentries_data=None,
                    entry_id=entry_id,
                )
                hass.config_entries._entries[entry_id] = entry  # noqa: SLF001
            for object_id, entry_id, types, state in (
                ("gate_door", "station-1", ["opened"], opened_1),
                ("garden_door", "station-1", ["opened"], "unknown"),
                ("gate_doorbell", "station-1", ["ring"], opened_1),
                ("other_door", "station-2", ["opened"], opened_1),
                ("other_ring", "station-2", ["ring"], opened_1),
            ):
                entity = registry.async_get_or_create(
                    "event", "bticino_c300x", object_id, suggested_object_id=object_id,
                    config_entry=hass.config_entries.async_get_entry(entry_id),
                )
                entity_sources(hass)[entity.entity_id] = {"domain": "bticino_c300x", "custom_component": True}
                hass.states.async_set(entity.entity_id, state, {"event_types": types})

            variables: dict[str, Any] = {"entry_id": "station-1"}
            for name in ("door_events", "door_states"):
                variables[name] = Template(blueprint["variables"][name], hass).async_render(variables)
            assert sorted(variables["door_events"]) == ["event.garden_door", "event.gate_door"]
            lookup = _blueprint("doorbell_notification.yaml")["action"][0]["variables"]["entrances"]
            assert Template(lookup, hass).async_render({
                "entry_id": "station-1", "entrance": [], "unit_name": "", "press": 1,
                "doorbell_event": "event.station",
            }) == ["event.gate_doorbell"]

            door = [item for item in _alert_steps(blueprint)[choose_index - 1]["wait_for_trigger"] if item.get("id") == "door_unlock"]
            fired: list[dict[str, Any]] = []

            async def action(run_variables: dict[str, Any], context: Any = None) -> None:
                fired.append(run_variables["trigger"])

            remove = await async_initialize_triggers(
                hass, await async_validate_trigger_config(hass, door), action,
                "automation", "phone", lambda *args, **kwargs: None, variables=variables,
            )
            for entity_id, state in (
                ("event.other_door", opened_2),
                ("event.gate_doorbell", opened_2),
                ("event.gate_door", "unavailable"), ("event.gate_door", opened_1),
                ("event.garden_door", "unavailable"), ("event.garden_door", "unknown"),
            ):
                hass.states.async_set(entity_id, state, {"event_types": ["opened"]})
                await hass.async_block_till_done()
            assert fired == [], filename
            timeout = Template(_alert_steps(blueprint)[choose_index - 1]["timeout"], hass)
            assert timeout.async_render({**variables, "notification_timeout_seconds": 37}) == 37
            hass.states.async_set("event.garden_door", opened_2, {"event_types": ["opened"]})
            await hass.async_block_till_done()
            assert [item["id"] for item in fired] == ["door_unlock"], filename
            # The same opening during notify delivery must clear the alert even
            # if no new state transition occurs once the wait starts.
            assert timeout.async_render({**variables, "notification_timeout_seconds": 60}) == 0
            from homeassistant.helpers import config_validation as cv
            from homeassistant.helpers.script import Script

            wait_step = _alert_steps(blueprint)[choose_index - 1]
            script = Script(hass, cv.SCRIPT_SCHEMA([wait_step]), "early_open", "automation")
            async with asyncio.timeout(2):
                result = await script.async_run(
                    {**variables, "notification_timeout_seconds": 60, "answer_action": "answer", "hangup_action": "hangup"},
                    core.Context(),
                )
            assert result is not None and result.variables["wait"]["trigger"] is None

            for branch in _alert_steps(blueprint)[choose_index]["choose"]:
                template = Template(branch["conditions"][0]["value_template"], hass)
                assert template.async_render({
                    "wait": {"trigger": fired[0]}, "answer_action": "answer", "hangup_action": "hangup",
                }) is False, filename
            assert remove is not None
            remove()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_android_ring_call_commands_are_sent_as_urgent_messages() -> None:
    """A command is a data message. Android holds a normal-priority one back
    while the phone dozes, so the phone keeps ringing after the door opened and
    the screen wakes late. Every command has to ask for high priority and
    immediate delivery, like the ringing notification itself."""

    data = _blueprint("doorbell_call_android.yaml")
    commands = []

    def collect(node: object) -> None:
        if isinstance(node, dict):
            payload = node.get("data")
            if (
                "service" in node
                and isinstance(payload, dict)
                and str(payload.get("message", "")).startswith(
                    ("command_", "clear_notification")
                )
            ):
                commands.append(payload)
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    collect(data["action"])

    assert sorted(command["message"] for command in commands) == [
        "clear_notification",
        "clear_notification",
        "clear_notification",
        "clear_notification",
        "clear_notification",
        "command_screen_on",
        "command_webview",
    ]
    for command in commands:
        assert command["data"]["priority"] == "high", command["message"]
        assert command["data"]["ttl"] == 0, command["message"]


def test_phone_action_ids_use_real_script_run_contexts(tmp_path):
    """Delayed actions must miss both notification waits and command branches."""
    import asyncio

    from homeassistant.core import Context, HomeAssistant, callback
    from homeassistant.helpers import config_validation as cv
    from homeassistant.helpers.script import Script
    from homeassistant.helpers.template import Template

    async def run():
        hass = HomeAssistant(str(tmp_path))
        try:
            emitted = []

            @callback
            def collect(event):
                emitted.append(dict(event.data))

            unsubscribe = hass.bus.async_listen("c300x_test_action_ids", collect)
            try:
                for platform in ("android", "ios"):
                    data = _blueprint(f"doorbell_call_{platform}.yaml")
                    assert "answer_action" not in data["variables"]
                    assert "hangup_action" not in data["variables"]
                    # Execute the production initialization step in HA, not a template
                    # environment that invents context availability before actions.
                    sequence = cv.SCRIPT_SCHEMA([
                        data["action"][0],
                        {"event": "c300x_test_action_ids", "event_data": {
                            "answer_action": "{{ answer_action }}",
                            "hangup_action": "{{ hangup_action }}",
                            "reply_action": "{{ reply_action }}",
                        }},
                    ])
                    script = Script(hass, sequence, f"test_{platform}", "automation")
                    contexts = [Context(), Context()]
                    for context in contexts:
                        await script.async_run(
                            {"action_scope": "AUTOMATION_FRONT_DOOR", "quick_replies": ["Wait.", "", ""]}, context,
                        )
                        await hass.async_block_till_done()
                    old, current = emitted[-2:]
                    for key in ("answer_action", "hangup_action", "reply_action"):
                        assert old[key] != current[key]
                        assert old[key].endswith(contexts[0].id)
                        assert current[key].endswith(contexts[1].id)

                    waits = []
                    conditions = []

                    def collect_contracts(node, waits, conditions):
                        if isinstance(node, dict):
                            for trigger in node.get("wait_for_trigger", []):
                                if trigger.get("event_type") == "mobile_app_notification_action":
                                    waits.append(trigger["event_data"]["action"])
                            if "value_template" in node and "platform" not in node:
                                conditions.append(node["value_template"])
                            for value in node.values():
                                collect_contracts(value, waits, conditions)
                        elif isinstance(node, list):
                            for value in node:
                                collect_contracts(value, waits, conditions)

                    collect_contracts(_alert_steps(data), waits, conditions)
                    # Answer, ring Hang Up, active-call Hang Up, the three quick
                    # replies and, on Android, the Reply button before them.
                    assert len(waits) == (7 if platform == "android" else 6)
                    expected = [Template(text, hass).async_render(current) for text in waits]
                    replies = {f"{current['reply_action']}_{number}" for number in (1, 2, 3)}
                    assert set(expected) - replies == set(current.values()) - (
                        {current["reply_action"]} if platform == "ios" else set()
                    )
                    assert replies <= set(expected)
                    assert not any(old_action in action for action in expected for old_action in old.values())
                    assert len(conditions) == (5 if platform == "android" else 4)
                    for key in ("answer_action", "hangup_action"):
                        for actions, accepted in ((old, False), (current, True)):
                            variables = {**current, "wait": {"trigger": {
                                "event": {"data": {"action": actions[key]}},
                            }}}
                            results = [bool(Template(text, hass).async_render(variables)) for text in conditions]
                            assert any(results) is accepted
                    # Notification replacement/cleanup still uses stable tags.
                    for key in ("ring_tag", "active_tag"):
                        template = Template(data["variables"][key], hass)
                        assert template.async_render({"action_scope": "FRONT", "context": contexts[0]}) == template.async_render({"action_scope": "FRONT", "context": contexts[1]})
            finally:
                unsubscribe()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_blueprint_texts_fit_both_station_models() -> None:
    """A blueprint serves a C300X and a C100X: its shown texts name no model.

    Only the integration name "BTicino C300X/C100X" stays, and the released default of the Android
    active-call channel: that value identifies the channel on the phone and is no label.
    """

    for directory in (BLUEPRINT_DIR, PACKAGED_BLUEPRINT_DIR):
        for path in directory.glob("*.yaml"):
            blueprint = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)["blueprint"]
            texts = [blueprint["name"], blueprint.get("description", "")]
            for key, field in blueprint.get("input", {}).items():
                texts += [str(field.get("name", "")), str(field.get("description", ""))]
                if key != "active_call_channel":
                    texts.append(str(field.get("default", "")))
            shown = " ".join(texts).replace("BTicino C300X/C100X", "")
            assert "C300X" not in shown and "C100X" not in shown, path.name


@pytest.mark.parametrize("filename", DOORBELL_BLUEPRINTS)
@pytest.mark.parametrize("scope", ["monitor", "entrance", "foreign_entrance"])
def test_doorbell_blueprint_runs_for_a_ring_not_for_a_reload(tmp_path: Path, filename: str, scope: str) -> None:
    """The blueprint's trigger, variables and condition run by Home Assistant itself.

    A reload of the event entity, with or without a previous state, a restart
    and the removal of the entity are no ring; only a new event time is.
    """

    import asyncio

    from homeassistant import bootstrap, config_entries, core, loader
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.condition import async_template
    from homeassistant.helpers.template import Template
    from homeassistant.helpers.trigger import (
        async_initialize_triggers,
        async_validate_trigger_config,
    )

    ring_1, ring_2 = "2026-11-26T10:00:00.000+00:00", "2026-11-26T10:05:00.000+00:00"
    blueprint = _blueprint(filename)

    async def run() -> None:
        hass = core.HomeAssistant(str(tmp_path))
        try:
            hass.config.skip_pip = True
            loader.async_setup(hass)
            hass.config_entries = config_entries.ConfigEntries(hass, {})
            await bootstrap.async_load_base_functionality(hass)
            from types import MappingProxyType

            entry = config_entries.ConfigEntry(
                domain="bticino_c300x", data={}, title="station", source="user", version=1, minor_version=1,
                options={}, unique_id=None, discovery_keys=MappingProxyType({}), subentries_data=None,
            )
            hass.config_entries._entries[entry.entry_id] = entry
            devices = dr.async_get(hass)
            def register(name, parent=None):
                device = devices.async_get_or_create(config_entry_id=entry.entry_id,
                    identifiers={(entry.domain, name)})
                if parent:
                    devices.async_update_device(device.id, via_device_id=parent)
                entity = er.async_get(hass).async_get_or_create("event", entry.domain, name,
                    suggested_object_id=name, config_entry=entry, device_id=device.id)
                return device.id, entity.entity_id

            station, station_event = register("hallway")
            entrance, unit_event = register("front", station)
            other, other_event = register("basement")
            _, sibling_event = register("gate", station)
            entity_id = station_event if scope == "monitor" else unit_event
            selection = {"station": other if scope == "foreign_entrance" else station,
                         "entrance": [] if scope == "monitor" else entrance}
            trigger = [{"platform": item["trigger"], "options": item["options"],
                        "target": {"device_id": selection[item["target"]["device_id"]]}}
                       for item in blueprint["trigger"]]
            triggered: list[dict[str, Any]] = []

            async def action(run_variables: dict[str, Any], context: Any = None) -> None:
                triggered.append(run_variables["trigger"])

            attrs = {"event_type": "ring", "call_id": "0badc0de-1", "press_seq": 1}
            for ringing in (station_event, unit_event, sibling_event, other_event):
                hass.states.async_set(ringing, ring_1, attrs)
            remove = await async_initialize_triggers(
                hass, await async_validate_trigger_config(hass, trigger), action,
                "automation", "doorbell", lambda *args, **kwargs: None,
            )

            async def states(*values: str | None) -> None:
                for value in values:
                    if value is None:
                        hass.states.async_remove(entity_id)
                    else:
                        hass.states.async_set(entity_id, value, {**attrs, "call_id": "0badc0de-2", "press_seq": 2})
                    await hass.async_block_till_done()

            def runs() -> list[str]:
                # The automation runs when its condition passes with the variables
                # the blueprint takes from the trigger (the entry id is known here).
                # A variable that fails to render fails the run with an error.
                condition = Template(blueprint["condition"][0]["value_template"], hass)
                started = []
                for item in triggered:
                    variables = {
                        name: Template(template, hass).async_render({"trigger": item})
                        for name, template in blueprint["variables"].items() if "trigger." in str(template)
                    }
                    variables["entry_id"] = "01JENTRY"
                    scope = Template(blueprint["condition"][-1]["value_template"], hass)
                    if (async_template(hass, condition, variables, trace_result=False)
                        and async_template(hass, scope, {**variables, **selection}, trace_result=False)):
                        started.append(item["to_state"].state)
                return started

            # A reload or restart: unavailable, then without a previous state or
            # with the restored one.
            await states("unavailable", "unknown")
            await states("unavailable", ring_1)
            await states("unavailable", "unknown", "unavailable", ring_1)
            # The entity is deleted (its stale unit device was removed) and comes
            # back: Home Assistant's state trigger fires for the removed state.
            await states(None, "unknown", None, "unavailable", ring_1)
            assert runs() == [], filename
            # A ring is a new event time.
            await states(ring_2)
            for ringing in (station_event, unit_event, sibling_event, other_event):
                if ringing != entity_id:
                    hass.states.async_set(ringing, ring_2, attrs)
            await hass.async_block_till_done()
            assert runs() == ([] if scope == "foreign_entrance" else [ring_2]), filename
            assert remove is not None
            remove()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_station_picker_has_one_label_across_blueprints() -> None:
    for filename in (*DOORBELL_BLUEPRINTS, "visitor_description_announcement.yaml", "calendar_display_reminder.yaml"):
        assert _blueprint(filename)["blueprint"]["input"]["station"]["name"] == "Monitor"


def test_ring_blueprints_offer_monitors_and_outdoor_devices() -> None:
    for filename in DOORBELL_BLUEPRINTS:
        inputs = _blueprint(filename)["blueprint"]["input"]
        monitors = ["Classe 300X"] if filename == "auto_reply.yaml" else ["Classe 300X", "Classe 100X"]
        for field, models in (("station", monitors), ("entrance", ["Outdoor unit"])):
            assert inputs[field]["selector"]["device"]["filter"] == [
                {"integration": "bticino_c300x", "model": model} for model in models
            ]
