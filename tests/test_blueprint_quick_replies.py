"""The phone alert blueprints with quick replies, and the announcement of a visitor
description, run by Home Assistant's own script engine."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components.blueprint import BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.util import dt as dt_util
from homeassistant.util import yaml as ha_yaml

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "blueprints" / "automation" / "bticino_c300x"
EVENT = "event.gate_doorbell_ring_event"
CAMERA = "camera.door_station"
CALL_ID = "0badc0de-3"
REPLY_INPUTS = ("quick_reply_1", "quick_reply_2", "quick_reply_3")


def rendered(filename: str, **inputs: Any) -> dict[str, Any]:
    """The blueprint as an automation made from it: defaults, then the given inputs."""

    source = ha_yaml.load_yaml(str(BLUEPRINT_DIR / filename))
    validated = Blueprint(source, schema=BLUEPRINT_SCHEMA)
    values = {key: item["default"] for key, item in validated.inputs.items() if "default" in item}
    values.update(inputs)
    result: dict[str, Any] = ha_yaml.substitute(source, values)
    return result


class Phone:
    """Home Assistant with a phone's notify service and the call actions stood in."""

    def __init__(self, tmp_path: Path) -> None:
        self._config_dir = str(tmp_path)
        self.notified: list[dict[str, Any]] = []
        self.called: list[tuple[str, dict[str, Any]]] = []
        # What the next replies end in: an error of the action, else the sentence is said.
        self.reply_errors: list[Exception] = []
        # What the station camera says of the current call when a reply failed,
        # and how long after the failure it says so.
        self.call_after_failure: tuple[str | None, str | None] | None = None
        self.call_news_delay = 0.0

    async def start(self) -> None:
        self.hass = hass = core.HomeAssistant(self._config_dir)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)

        self._shown = asyncio.Condition()

        async def notify(call: core.ServiceCall) -> None:
            self.notified.append(dict(call.data))
            async with self._shown:
                self._shown.notify_all()

        async def call_action(call: core.ServiceCall) -> None:
            self.called.append((call.service, dict(call.data)))

        async def reply(call: core.ServiceCall) -> dict[str, Any] | None:
            self.called.append((call.service, dict(call.data)))
            if self.reply_errors:
                if self.call_after_failure is not None:
                    self.hass.loop.call_later(self.call_news_delay, self.camera_names_call, *self.call_after_failure)
                raise self.reply_errors.pop(0)
            return {"call_id": call.data["call_id"], "played": True, "duration": 2.1} if call.return_response else None

        # The ringing unit, as the blueprints look up its station: an entity of a device.
        entry = config_entries.ConfigEntry(
            domain="bticino_c300x", data={"station_id": "station"}, title="station", source="user", version=1, minor_version=1,
            options={}, unique_id=None, discovery_keys=MappingProxyType({}), subentries_data=None,
            entry_id="station",
        )
        hass.config_entries._entries["station"] = entry  # noqa: SLF001
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id="station", identifiers={("bticino_c300x", "station:unit:20")},
        )
        er.async_get(hass).async_get_or_create(
            "event", "bticino_c300x", "gate_ring", suggested_object_id="gate_doorbell_ring_event",
            config_entry=entry, device_id=device.id,
        )
        hass.services.async_register("notify", "phone", notify)
        for name in ("answer_call", "hangup_call"):
            hass.services.async_register("bticino_c300x", name, call_action)
        # As the integration registers it: the reply has a response, also without being asked for one.
        hass.services.async_register(
            "bticino_c300x", "reply_to_call", reply, supports_response=core.SupportsResponse.OPTIONAL,
        )
        hass.services.async_register("tts", "speak", call_action)

    def camera_names_call(self, call_id: str | None, call_state: str | None, state: str = "idle") -> None:
        """The station camera with the current call, as the doorbell event names that camera."""

        self.hass.states.async_set(EVENT, "2026-12-10T10:00:00.000+00:00", {"call_id": CALL_ID, "camera_entity_id": CAMERA})
        self.hass.states.async_set(CAMERA, state, {"call_id": call_id, "call_state": call_state})

    def alerts(self) -> list[dict[str, Any]]:
        """The notifications the phone shows; commands and clears are not shown."""

        return [item for item in self.notified if "title" in item]

    def cleared(self) -> list[str]:
        return [item["data"]["tag"] for item in self.notified if item["message"] == "clear_notification"]

    async def run_automation(self, blueprint: dict[str, Any], taps: Any) -> None:
        """Run the automation for one ring; ``taps`` presses buttons of the alerts."""

        state = core.State(EVENT, "2026-12-10T10:00:00.000+00:00", {"call_id": CALL_ID})
        # The conditions read the station's sensors; the actions are what is run here.
        sequence = await async_validate_actions_config(
            self.hass, cv.SCRIPT_SCHEMA([{"variables": blueprint["variables"]}, *blueprint["action"]]),
        )
        script = Script(self.hass, sequence, "phone_alert", "automation")
        run = asyncio.create_task(script.async_run(
            {
                "trigger": {"to_state": state, "from_state": None},
                "this": {"entity_id": "automation.front_door_alert"},
            },
            core.Context(),
        ))
        try:
            async with asyncio.timeout(5):
                await taps(self)
                await run
        finally:
            if not run.done():
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)

    async def shown(self, count: int) -> dict[str, Any]:
        """Wait until the phone shows its ``count``-th alert and the automation waits for a tap."""

        async with self._shown:
            await self._shown.wait_for(lambda: len(self.alerts()) >= count)
        # The step after the notification attaches the triggers of the buttons.
        await asyncio.sleep(0.1)
        return self.alerts()[count - 1]

    async def tap(self, action: str) -> None:
        self.hass.bus.async_fire("mobile_app_notification_action", {"action": action})
        await asyncio.sleep(0.05)


def with_phone(tmp_path: Path, scenario: Any) -> None:
    async def main() -> None:
        phone = Phone(tmp_path)
        await phone.start()
        try:
            await scenario(phone)
        finally:
            await phone.hass.async_stop(force=True)

    asyncio.run(main())


def blueprint_for(platform: str, *replies: str, timeout: int = 30) -> dict[str, Any]:
    return rendered(
        f"doorbell_call_{platform}.yaml", station="station", notify_service="notify.phone",
        notification_timeout_seconds=timeout, **dict(zip(REPLY_INPUTS, replies, strict=False)),
    )


REPLY = {
    "message": "Leave it at the door.", "call_id": CALL_ID, "entity_id": [EVENT],
}


def test_ios_new_ring_clears_the_interrupted_active_call(tmp_path: Path) -> None:
    async def scenario(phone: Phone) -> None:
        blueprint = blueprint_for("ios")
        sequence = await async_validate_actions_config(
            phone.hass, cv.SCRIPT_SCHEMA([{"variables": blueprint["variables"]}, *blueprint["action"]]),
        )
        script = Script(phone.hass, sequence, "phone_alert", "automation", script_mode=blueprint["mode"])

        def ring(call_id: str) -> asyncio.Task:
            state = core.State(EVENT, "ring", {"call_id": call_id, "camera_entity_id": CAMERA, "press_seq": 1})
            return asyncio.create_task(script.async_run({
                "trigger": {"to_state": state, "from_state": None},
                "this": {"entity_id": "automation.front_door_alert", "attributes": {"current": script.runs}},
            }, core.Context()))

        first = ring("call-a")
        try:
            async with asyncio.timeout(5):
                alert = await phone.shown(1)
                assert not phone.cleared()
                await phone.tap(alert["data"]["actions"][0]["action"])
                active = await phone.shown(2)
                assert active["message"] == "Call active"
                second = ring("call-b")
                try:
                    new = await phone.shown(3)
                    assert new["data"]["tag"] == alert["data"]["tag"]
                    assert phone.cleared() == [alert["data"]["tag"], active["data"]["tag"]]
                    assert [name for name, _ in phone.called] == ["answer_call"]
                finally:
                    second.cancel()
                    await asyncio.gather(second, return_exceptions=True)
        finally:
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)

    with_phone(tmp_path, scenario)


def test_android_offers_the_sentences_behind_a_reply_button(tmp_path: Path) -> None:
    """Android shows three buttons: Reply takes the place of Open and turns the
    same notification, without a new ring, into the list of sentences."""

    blueprint = blueprint_for("android", "Please wait.", " ", "Leave it at the door.")

    async def scenario(phone: Phone) -> None:
        async def taps(phone: Phone) -> None:
            ring = await phone.shown(1)
            buttons = ring["data"]["actions"]
            assert [button["title"] for button in buttons] == ["Answer", "Hang up", "Reply"]
            assert len(buttons) == 3
            assert buttons[2]["action"].startswith("C300X_ANDROID_RING_REPLY_AUTOMATION_FRONT_DOOR_ALERT_")
            # A tap on the notification itself still opens the dashboard.
            assert ring["data"]["clickAction"] == "/lovelace/c300x"
            await phone.tap(buttons[2]["action"])
            sentences = await phone.shown(2)
            assert sentences["message"] == "Choose what Home Assistant says to the visitor."
            assert sentences["data"]["tag"] == ring["data"]["tag"]
            assert sentences["data"]["channel"] == ring["data"]["channel"]
            assert sentences["data"]["alert_once"] is True
            assert sentences["data"]["actions"] == [
                {"action": buttons[2]["action"] + "_1", "title": "Please wait."},
                {"action": buttons[2]["action"] + "_3", "title": "Leave it at the door."},
            ]
            assert phone.called == []
            await phone.tap(sentences["data"]["actions"][1]["action"])

        await phone.run_automation(blueprint, taps)
        assert phone.called == [("reply_to_call", REPLY)]
        # The alert is cleared before the sentence is spoken, which takes seconds.
        assert phone.cleared() == [phone.alerts()[0]["data"]["tag"]]
        assert phone.notified[-1]["message"] == "clear_notification"

    with_phone(tmp_path, scenario)


def test_android_sentences_that_nobody_taps_time_out_without_a_reply(tmp_path: Path) -> None:
    blueprint = blueprint_for("android", "Please wait.", timeout=1)

    async def scenario(phone: Phone) -> None:
        async def taps(phone: Phone) -> None:
            ring = await phone.shown(1)
            await phone.tap(ring["data"]["actions"][2]["action"])
            await phone.shown(2)
            # A button of an older ring, still on a phone, is not this ring's.
            await phone.tap("C300X_ANDROID_RING_REPLY_AUTOMATION_FRONT_DOOR_ALERT_older_1")

        await phone.run_automation(blueprint, taps)
        assert phone.called == []
        assert phone.cleared() == [phone.alerts()[0]["data"]["tag"]]

    with_phone(tmp_path, scenario)


def test_ios_adds_a_button_for_every_sentence(tmp_path: Path) -> None:
    blueprint = blueprint_for("ios", "", "Please wait.", "Leave it at the door.")

    async def scenario(phone: Phone) -> None:
        async def taps(phone: Phone) -> None:
            ring = await phone.shown(1)
            buttons = ring["data"]["actions"]
            assert [button["title"] for button in buttons] == [
                "Answer", "Hang up", "Open", "Please wait.", "Leave it at the door.",
            ]
            reply = buttons[4]
            assert reply["action"].startswith("C300X_IOS_RING_REPLY_AUTOMATION_FRONT_DOOR_ALERT_")
            assert reply["action"].endswith("_3")
            # Like Hang up: from the lock screen, without opening the app.
            assert reply["activationMode"] == "background" and reply["authenticationRequired"] is False
            await phone.tap(reply["action"])

        await phone.run_automation(blueprint, taps)
        assert phone.called == [("reply_to_call", REPLY)]
        assert phone.cleared() == [phone.alerts()[0]["data"]["tag"]]
        assert len(phone.alerts()) == 1

    with_phone(tmp_path, scenario)


async def tap_sentence(phone: Phone, platform: str, shown: int) -> tuple[dict[str, Any], int]:
    """Tap the sentence of the ``shown``-th alert; that alert and the number of alerts shown by then."""

    ring = await phone.shown(shown)
    if platform == "android":
        await phone.tap(ring["data"]["actions"][2]["action"])
        shown += 1
        await phone.tap((await phone.shown(shown))["data"]["actions"][0]["action"])
    else:
        await phone.tap(ring["data"]["actions"][3]["action"])
    return ring, shown


@pytest.mark.parametrize("platform", ["android", "ios"])
@pytest.mark.parametrize("error", [
    # Refused before the call was touched: busy, a codec Home Assistant cannot encode.
    ServiceValidationError("the station is busy"),
    HomeAssistantError("Home Assistant cannot encode Speex"),
])
def test_a_reply_that_fails_brings_the_alert_back_and_it_can_be_answered(
    tmp_path: Path, platform: str, error: Exception,
) -> None:
    blueprint = blueprint_for(platform, "Please wait.")

    async def scenario(phone: Phone) -> None:
        phone.camera_names_call(CALL_ID, "ringing")
        phone.reply_errors = [error]

        async def taps(phone: Phone) -> None:
            ring, shown = await tap_sentence(phone, platform, 1)
            again = await phone.shown(shown + 1)
            assert phone.called == [("reply_to_call", {**REPLY, "message": "Please wait."})]
            # The same alert with the same buttons, and it says why it is back.
            assert again["message"] == "The reply could not be said. You can still answer."
            assert again["title"] == ring["title"]
            assert again["data"] == ring["data"]
            assert again["data"]["entity_id"] == CAMERA
            await phone.tap(again["data"]["actions"][0]["action"])
            active = await phone.shown(shown + 2)
            assert active["message"] == "Call active"
            await phone.tap(active["data"]["actions"][0]["action"])

        await phone.run_automation(blueprint, taps)
        assert [name for name, _data in phone.called] == ["reply_to_call", "answer_call", "hangup_call"]
        assert phone.called[1][1] == {"call_id": CALL_ID, "entity_id": [EVENT]}

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
@pytest.mark.parametrize(("call", "delay"), [
    # The visitor left or someone hung up: the station has no current call.
    ((None, None), 0.0),
    # The end of the call reaches Home Assistant after the action refused.
    ((None, None), 0.5),
    # Answered at the station or in the manufacturer's app, or by the reply
    # itself, which failed after its answer and hangs up.
    ((CALL_ID, "answered"), 0.0),
    # The next ring is the current call already.
    (("0badc0de-4", "ringing"), 0.0),
])
def test_a_reply_that_fails_because_the_call_is_over_brings_no_alert_back(
    tmp_path: Path, platform: str, call: tuple[str | None, str | None], delay: float,
) -> None:
    blueprint = blueprint_for(platform, "Please wait.")

    async def scenario(phone: Phone) -> None:
        phone.camera_names_call(CALL_ID, "ringing")
        phone.reply_errors = [ServiceValidationError("the call is not ringing")]
        phone.call_after_failure, phone.call_news_delay = call, delay

        async def taps(phone: Phone) -> None:
            await tap_sentence(phone, platform, 1)

        # The automation ends by itself: nothing is left to answer.
        await phone.run_automation(blueprint, taps)
        assert [name for name, _data in phone.called] == ["reply_to_call"]
        assert len(phone.alerts()) == (2 if platform == "android" else 1)
        assert all(alert["message"] != "The reply could not be said. You can still answer." for alert in phone.alerts())
        # Cleared when the sentence was tapped, as at any end of a call.
        assert phone.cleared() == [phone.alerts()[0]["data"]["tag"]]
        assert phone.notified[-1]["message"] == "clear_notification"

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
@pytest.mark.parametrize("camera_state", [None, "unavailable"])
def test_a_reply_that_fails_brings_the_alert_back_while_the_call_is_not_known(
    tmp_path: Path, platform: str, camera_state: str | None,
) -> None:
    """Without the station camera, or while the agent is away, nothing says the call is over."""

    blueprint = blueprint_for(platform, "Please wait.")

    async def scenario(phone: Phone) -> None:
        if camera_state is not None:
            phone.camera_names_call(None, None, camera_state)
        phone.reply_errors = [HomeAssistantError("the agent does not answer")]

        async def taps(phone: Phone) -> None:
            _ring, shown = await tap_sentence(phone, platform, 1)
            again = await phone.shown(shown + 1)
            assert again["message"] == "The reply could not be said. You can still answer."
            await phone.tap(again["data"]["actions"][1]["action"])

        await phone.run_automation(blueprint, taps)
        assert [name for name, _data in phone.called] == ["reply_to_call", "hangup_call"]

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
def test_after_a_failed_reply_the_sentence_can_be_tried_again(tmp_path: Path, platform: str) -> None:
    blueprint = blueprint_for(platform, "Please wait.")

    async def scenario(phone: Phone) -> None:
        phone.camera_names_call(CALL_ID, "ringing")
        phone.reply_errors = [HomeAssistantError("the station is busy")]

        async def taps(phone: Phone) -> None:
            _ring, shown = await tap_sentence(phone, platform, 1)
            _again, shown = await tap_sentence(phone, platform, shown + 1)
            assert len(phone.alerts()) == shown

        await phone.run_automation(blueprint, taps)
        # The second reply was said: no alert comes back and the last one is cleared.
        assert [name for name, _data in phone.called] == ["reply_to_call", "reply_to_call"]
        assert len(phone.alerts()) == (4 if platform == "android" else 2)
        assert phone.notified[-1]["message"] == "clear_notification"

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
def test_an_alert_that_came_back_and_nobody_touches_is_cleared_at_its_timeout(tmp_path: Path, platform: str) -> None:
    blueprint = blueprint_for(platform, "Please wait.", timeout=1)

    async def scenario(phone: Phone) -> None:
        phone.camera_names_call(CALL_ID, "ringing")
        phone.reply_errors = [HomeAssistantError("the station is busy")]

        async def taps(phone: Phone) -> None:
            _ring, shown = await tap_sentence(phone, platform, 1)
            await phone.shown(shown + 1)

        await phone.run_automation(blueprint, taps)
        assert len(phone.called) == 1
        assert phone.notified[-1] == {
            "message": "clear_notification", "data": {"tag": phone.alerts()[0]["data"]["tag"], **(
                {"priority": "high", "ttl": 0} if platform == "android" else {}
            )},
        }

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
def test_without_a_quick_reply_the_alert_is_the_one_it_was(tmp_path: Path, platform: str) -> None:
    blueprint = blueprint_for(platform)

    async def scenario(phone: Phone) -> None:
        async def taps(phone: Phone) -> None:
            ring = await phone.shown(1)
            buttons = ring["data"]["actions"]
            answer, hangup = buttons[0]["action"], buttons[1]["action"]
            path = "/lovelace/c300x"
            if platform == "android":
                assert buttons == [
                    {"action": answer, "title": "Answer"},
                    {"action": hangup, "title": "Hang up", "destructive": True},
                    {"action": "URI", "title": "Open", "uri": path},
                ]
            else:
                assert buttons == [
                    {"action": answer, "title": "Answer", "uri": path,
                     "activationMode": "foreground", "authenticationRequired": False},
                    {"action": hangup, "title": "Hang up", "activationMode": "background",
                     "authenticationRequired": False, "destructive": True},
                    {"action": "URI", "title": "Open", "uri": path},
                ]
            await phone.tap(hangup)

        await phone.run_automation(blueprint, taps)
        assert phone.called == [("hangup_call", {"call_id": CALL_ID, "entity_id": [EVENT]})]
        assert len(phone.alerts()) == 1

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("platform", ["android", "ios"])
def test_a_sentence_with_quotes_stays_one_button(tmp_path: Path, platform: str) -> None:
    sentence = 'I\'m not in. Say "hello" to the dog.'
    blueprint = blueprint_for(platform, sentence)

    async def scenario(phone: Phone) -> None:
        async def taps(phone: Phone) -> None:
            ring = await phone.shown(1)
            if platform == "android":
                await phone.tap(ring["data"]["actions"][2]["action"])
                ring = await phone.shown(2)
            button = ring["data"]["actions"][-1]
            assert button["title"] == sentence
            await phone.tap(button["action"])

        await phone.run_automation(blueprint, taps)
        assert phone.called == [("reply_to_call", {**REPLY, "message": sentence})]

    with_phone(tmp_path, scenario)


@pytest.mark.parametrize("filename", ["doorbell_call_android.yaml", "doorbell_call_ios.yaml"])
def test_the_quick_replies_are_optional_inputs(filename: str) -> None:
    inputs = Blueprint(ha_yaml.load_yaml(str(BLUEPRINT_DIR / filename)), schema=BLUEPRINT_SCHEMA).inputs
    for name in REPLY_INPUTS:
        assert inputs[name]["default"] == ""
        assert "text" in inputs[name]["selector"]
    # An automation saved before the inputs existed gets the defaults: no button.
    assert "quick" in inputs["quick_reply_1"]["name"].lower()


# The announcement of a visitor description.

def announcement(**inputs: Any) -> dict[str, Any]:
    return rendered(
        "visitor_description_announcement.yaml", station="station", tts_entity="tts.piper",
        media_players=["media_player.kitchen", "media_player.hall"], **inputs,
    )


async def announce(phone: Phone, blueprint: dict[str, Any], trigger: dict[str, Any]) -> None:
    sequence = await async_validate_actions_config(phone.hass, cv.SCRIPT_SCHEMA([
        {"variables": blueprint["variables"]}, *blueprint["condition"], *blueprint["action"],
    ]))
    await Script(phone.hass, sequence, "announcement", "automation").async_run(
        {"trigger": trigger}, core.Context(),
    )


def test_new_descriptions_only_from_selected_monitor_even_with_identical_words(tmp_path: Path) -> None:
    from unittest.mock import Mock

    from custom_components.bticino_c300x import device_trigger
    from custom_components.bticino_c300x.const import DOMAIN
    from custom_components.bticino_c300x.visitor_journal import (
        DATA_STREAM_SNAPSHOTS,
        VisitorJournal,
    )

    blueprint = announcement()
    assert blueprint["mode"] == "queued"

    async def scenario(phone: Phone) -> None:
        hass = phone.hass
        station = dr.async_get(hass).async_get_or_create(
            config_entry_id="station", identifiers={(DOMAIN, "station")},
        )
        entry = hass.config_entries.async_get_entry("station")
        journal = VisitorJournal(hass, entry)
        journal.store = Mock()
        hass.data[DOMAIN] = {DATA_STREAM_SNAPSHOTS: {"station": SimpleNamespace(journal=journal)}}
        now = dt_util.utcnow().timestamp()
        journal.records = {key: {"id": key, "at": now - 10} for key in ("a", "b", "c")}
        assert journal.set_description("a", "Restored.", now - 2)

        async def run(variables, context):
            await announce(phone, blueprint, variables["trigger"])

        config = {**blueprint["trigger"][0], "device_id": station.id}
        remove = await device_trigger.async_attach_trigger(hass, config, run, {"trigger_data": {}})
        journal.invalidate()
        other = VisitorJournal(hass, SimpleNamespace(entry_id="other"))
        other.store = Mock()
        other.records["a"] = {"at": now - 10}
        assert other.set_description("a", "Other station.", now)
        await hass.async_block_till_done()
        assert not phone.called
        for key in ("b", "b", "c"):
            assert journal.set_description(key, "A courier.", now)
        await hass.async_block_till_done()
        remove()
        assert journal.set_description("a", "After removal.", now)
        await hass.async_block_till_done()
        assert phone.called == [("speak", {
            "entity_id": ["tts.piper"], "media_player_entity_id": ["media_player.kitchen", "media_player.hall"],
            "message": "At the door: A courier.",
        })] * 2

    with_phone(tmp_path, scenario)


def test_the_announcement_checks_freshness_and_conditions(tmp_path: Path) -> None:
    home = [{"condition": "state", "entity_id": "zone.home", "state": "0"}]
    blueprint = announcement(only_when=[{"condition": "not", "conditions": home}], intro="")

    async def scenario(phone: Phone) -> None:
        new = {"visitor_description": "A courier.", "described_at": dt_util.utcnow().timestamp()}
        phone.hass.states.async_set("zone.home", "0")
        await announce(phone, blueprint, new)
        phone.hass.states.async_set("zone.home", "2")
        for invalid in ({"described_at": 0}, {"visitor_description": ""}, {"visitor_description": "unavailable"}):
            await announce(phone, blueprint, new | invalid)
        assert not phone.called
        await announce(phone, blueprint, new)
        assert [call[1]["message"] for call in phone.called] == ["A courier."]

    with_phone(tmp_path, scenario)


def test_the_announcement_inputs_name_what_to_choose() -> None:
    source = ha_yaml.load_yaml(str(BLUEPRINT_DIR / "visitor_description_announcement.yaml"))
    inputs = BLUEPRINT_SCHEMA(source)["blueprint"]["input"]
    assert "description_sensor" not in inputs
    assert [item["model"] for item in inputs["station"]["selector"]["device"]["filter"]] == [
        "Classe 300X", "Classe 100X",
    ]
    assert inputs["tts_entity"]["selector"]["entity"]["filter"] == [{"domain": ["tts"]}]
    assert inputs["media_players"]["selector"]["entity"]["multiple"] is True
    assert inputs["only_when"]["default"] == [] and "condition" in inputs["only_when"]["selector"]
    assert "AI Task" in source["blueprint"]["description"]


def test_auto_reply_after_wait_requires_same_press_and_entrance(tmp_path: Path) -> None:
    async def scenario(phone: Phone) -> None:
        hass = phone.hass
        devices = dr.async_get(hass)
        station = devices.async_get_or_create(
            config_entry_id="station", identifiers={("bticino_c300x", "station")},
        )
        unit = er.async_get(hass).async_get(EVENT).device_id
        devices.async_update_device(unit, via_device_id=station.id)
        blueprint = rendered("auto_reply.yaml", station=station.id, entrance=unit, message="Hello", delay_seconds=0)
        assert blueprint["mode"] == "restart"
        sequence = await async_validate_actions_config(hass, cv.SCRIPT_SCHEMA(blueprint["action"]))
        script = Script(hass, sequence, "automatic reply", "automation")
        attrs = {"call_id": CALL_ID, "press_seq": 1}
        hass.states.async_set(EVENT, "ring", attrs)
        variables = {
            "trigger": {"to_state": hass.states.get(EVENT)}, "station": station.id,
            "entrance": unit, "doorbell_event": EVENT, "doorbell_device": unit, **attrs,
        }
        for change in ({"press_seq": 2}, {"call_id": "another"}, {}):
            hass.states.async_set(EVENT, "ring", attrs | change)
            await script.async_run(variables, core.Context())
        assert phone.called == [("reply_to_call", {"entity_id": [EVENT], "message": "Hello", **attrs})]
        devices.async_update_device(unit, via_device_id=None)
        await script.async_run(variables, core.Context())
        assert len(phone.called) == 1

    with_phone(tmp_path, scenario)
