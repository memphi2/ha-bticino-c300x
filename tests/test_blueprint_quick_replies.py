"""The phone alert blueprints with quick replies, and the announcement of a visitor
description, run by Home Assistant's own script engine."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components.blueprint import BLUEPRINT_SCHEMA
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.helpers.trigger import (
    async_initialize_triggers,
    async_validate_trigger_config,
)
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
    validated = BLUEPRINT_SCHEMA(source)
    values = {key: item["default"] for key, item in validated["blueprint"]["input"].items() if "default" in item}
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
            domain="bticino_c300x", data={}, title="station", source="user", version=1, minor_version=1,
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
        f"doorbell_call_{platform}.yaml", doorbell_event=EVENT, notify_service="notify.phone",
        notification_timeout_seconds=timeout, **dict(zip(REPLY_INPUTS, replies, strict=False)),
    )


REPLY = {
    "message": "Leave it at the door.", "call_id": CALL_ID, "entity_id": [EVENT],
}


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
                    {"action": answer, "title": "Answer", "uri": f"{path}?c300x_ring_answer=",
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
    inputs = BLUEPRINT_SCHEMA(ha_yaml.load_yaml(str(BLUEPRINT_DIR / filename)))["blueprint"]["input"]
    for name in REPLY_INPUTS:
        assert inputs[name]["default"] == ""
        assert "text" in inputs[name]["selector"]
    # An automation saved before the inputs existed gets the defaults: no button.
    assert "quick" in inputs["quick_reply_1"]["name"].lower()


# The announcement of a visitor description.

SENSOR = "sensor.door_station_visitor_description"


def announcement(**inputs: Any) -> dict[str, Any]:
    return rendered(
        "visitor_description_announcement.yaml", description_sensor=SENSOR, tts_entity="tts.piper",
        media_players=["media_player.kitchen", "media_player.hall"], **inputs,
    )


def description_state(text: str, seconds_ago: float, visit: str = "a") -> core.State:
    described_at = dt_util.utcnow().timestamp() - seconds_ago
    return core.State(SENSOR, text, {
        "visit_id": visit, "described_at": dt_util.utc_from_timestamp(described_at).isoformat(),
    })


async def announce(phone: Phone, blueprint: dict[str, Any], old: core.State | None, new: core.State) -> None:
    sequence = await async_validate_actions_config(phone.hass, cv.SCRIPT_SCHEMA([
        {"variables": blueprint["variables"]}, *blueprint["condition"], *blueprint["action"],
    ]))
    await Script(phone.hass, sequence, "announcement", "automation").async_run(
        {"trigger": {"to_state": new, "from_state": old}}, core.Context(),
    )
    await phone.hass.async_block_till_done()


def test_a_new_description_is_spoken_on_the_speakers(tmp_path: Path) -> None:
    blueprint = announcement()
    assert blueprint["mode"] == "queued"

    async def scenario(phone: Phone) -> None:
        said = {"entity_id": ["tts.piper"], "media_player_entity_id": ["media_player.kitchen", "media_player.hall"]}
        before = description_state("Two children.", 900, "a")
        await announce(phone, blueprint, before, description_state("A courier with a parcel.", 2, "b"))
        assert phone.called == [("speak", {**said, "message": "At the door: A courier with a parcel."})]
        # The same words for the next visitor are a new description.
        phone.called.clear()
        await announce(phone, blueprint, description_state("A courier.", 600, "b"), description_state("A courier.", 1, "c"))
        assert phone.called == [("speak", {**said, "message": "At the door: A courier."})]
        # The first description ever: there was no state before.
        phone.called.clear()
        await announce(phone, blueprint, None, description_state("A neighbour.", 1))
        assert [call[1]["message"] for call in phone.called] == ["At the door: A neighbour."]

    with_phone(tmp_path, scenario)


def test_the_same_words_for_the_next_visitor_start_the_announcement(tmp_path: Path) -> None:
    """Through Home Assistant's own trigger: only the attributes of the sensor change."""

    blueprint = announcement()

    async def scenario(phone: Phone) -> None:
        hass = phone.hass
        started: list[core.State] = []

        async def run(variables: dict[str, Any], context: core.Context | None = None) -> None:
            started.append(variables["trigger"]["to_state"])

        config = await async_validate_trigger_config(hass, cv.TRIGGER_SCHEMA(blueprint["trigger"]))
        remove = await async_initialize_triggers(
            hass, config, run, "automation", "announcement", lambda *args, **kwargs: None,
        )
        assert remove is not None
        for visit in ("a", "b"):
            new = description_state("A courier.", 1, visit)
            hass.states.async_set(SENSOR, new.state, new.attributes)
            await hass.async_block_till_done()
        remove()
        assert [state.attributes["visit_id"] for state in started] == ["a", "b"]

    with_phone(tmp_path, scenario)


def test_what_is_no_new_description_is_not_spoken(tmp_path: Path) -> None:
    blueprint = announcement()

    async def scenario(phone: Phone) -> None:
        fresh = description_state("A courier.", 2, "b")
        for old, new in (
            # Another attribute changed, or the entity was written again.
            (fresh, core.State(SENSOR, "A courier.", {**fresh.attributes, "media_content_id": "x"})),
            # Home Assistant restarted: the sensor has its last description again.
            (None, description_state("A courier.", 3600, "b")),
            (core.State(SENSOR, "unavailable"), description_state("A courier.", 3600, "b")),
            (fresh, core.State(SENSOR, "unknown", {"described_at": None})),
            (fresh, core.State(SENSOR, "", {"described_at": dt_util.utcnow().isoformat()})),
        ):
            await announce(phone, blueprint, old, new)
        assert phone.called == []

    with_phone(tmp_path, scenario)


def test_the_announcement_can_depend_on_someone_being_home(tmp_path: Path) -> None:
    home = [{"condition": "state", "entity_id": "zone.home", "state": "0"}]
    blueprint = announcement(only_when=[{"condition": "not", "conditions": home}], intro="")

    async def scenario(phone: Phone) -> None:
        new = description_state("A courier.", 1, "b")
        phone.hass.states.async_set("zone.home", "0")
        await announce(phone, blueprint, None, new)
        assert phone.called == []
        phone.hass.states.async_set("zone.home", "2")
        await announce(phone, blueprint, None, new)
        # Without an introduction the description stands alone.
        assert [call[1]["message"] for call in phone.called] == ["A courier."]

    with_phone(tmp_path, scenario)


def test_the_announcement_inputs_name_what_to_choose() -> None:
    source = ha_yaml.load_yaml(str(BLUEPRINT_DIR / "visitor_description_announcement.yaml"))
    inputs = BLUEPRINT_SCHEMA(source)["blueprint"]["input"]
    assert inputs["description_sensor"]["selector"]["entity"]["filter"] == [
        {"integration": "bticino_c300x", "domain": ["sensor"]},
    ]
    assert inputs["tts_entity"]["selector"]["entity"]["filter"] == [{"domain": ["tts"]}]
    assert inputs["media_players"]["selector"]["entity"]["multiple"] is True
    assert inputs["only_when"]["default"] == [] and "condition" in inputs["only_when"]["selector"]
    assert "AI Task" in source["blueprint"]["description"]
