"""Display alarm requests must distinguish denied, pending and confirmed commands."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.bticino_c300x import executor, webhook
from custom_components.bticino_c300x.const import CONF_ALARM_ENTITY_ID


def setup_alarm_service(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    entry = SimpleNamespace(
        entry_id="test",
        data={CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"},
        options={},
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(),
    )
    hass.states.async_set("alarm_control_panel.home", "armed_away")
    return hass, entry


@pytest.mark.parametrize(
    "reason,code,expected_error",
    [
        ("invalid_code", "test-secret", "invalid_code"),
        ("rejected", None, "alarm_command_rejected"),
        ("unconfirmed", None, "alarm_state_unchanged"),
        ("unconfirmed", "test-valid-code", "alarm_state_unchanged"),
    ],
)
def test_alarm_service_reports_rejected_or_unconfirmed_commands(
    tmp_path, monkeypatch, reason, code, expected_error
):
    async def run():
        hass, entry = setup_alarm_service(tmp_path)
        calls = []

        async def disarm(call):
            calls.append(call)
            if reason == "invalid_code":
                raise ServiceValidationError("Invalid code: test-secret")
            if reason == "rejected":
                raise ServiceValidationError("Device rejected command: test-secret")
            # An accepted service call need not result in a changed alarm state.

        hass.services.async_register("alarm_control_panel", "alarm_disarm", disarm)
        monkeypatch.setattr(executor, "_ALARM_STATE_CHANGE_TIMEOUT_SECONDS", 0)
        result = await executor.async_execute_alarm_command(hass, entry, "disarm", code)
        assert result["error"] == expected_error
        assert "test-secret" not in str(result)
        assert len(calls) == 1
        assert hass.states.get("alarm_control_panel.home").state == "armed_away"

    asyncio.run(run())


def test_the_wait_for_the_alarm_includes_the_service_call(tmp_path, monkeypatch):
    """The display waits a fixed time for the answer, however long the service takes."""
    async def run():
        hass, entry = setup_alarm_service(tmp_path)

        async def disarm(_call):
            await asyncio.sleep(0.4)

        hass.services.async_register("alarm_control_panel", "alarm_disarm", disarm)
        monkeypatch.setattr(executor, "_ALARM_STATE_CHANGE_TIMEOUT_SECONDS", 0.5)
        monkeypatch.setattr(executor, "_ALARM_STATE_CHANGE_INTERVAL_SECONDS", 0.02)
        started = asyncio.get_running_loop().time()
        result = await executor.async_execute_alarm_command(hass, entry, "disarm", None)
        assert result["error"] == "alarm_state_unchanged"
        assert asyncio.get_running_loop().time() - started < 0.8

    asyncio.run(run())


def test_alarm_service_reports_preflight_block_without_dispatch(tmp_path, monkeypatch):
    async def run():
        hass, entry = setup_alarm_service(tmp_path)
        calls = []

        async def arm(call):
            calls.append(call)

        hass.services.async_register("alarm_control_panel", "alarm_arm_home", arm)
        monkeypatch.setattr(
            executor,
            "_alarmo_command_preflight",
            lambda *_args, **_kwargs: {
                "ready": False,
                "blocking_sensors": [],
                "blocking_sensor_count": 1,
            },
        )
        result = await executor.async_execute_alarm_command(hass, entry, "arm_home", None)
        assert result["error"] == "not_ready_to_arm"
        assert calls == []

    asyncio.run(run())


@pytest.mark.parametrize("explicit", [True, False])
def test_bypass_with_wrong_pin_does_not_offer_bypass_again(tmp_path, monkeypatch, explicit):
    async def run():
        hass, entry = setup_alarm_service(tmp_path)
        entity = "alarm_control_panel.home"
        hass.states.async_set(entity, "disarmed")
        calls = []

        async def arm(call):
            calls.append(call.data["force"])
            if explicit:
                raise ServiceValidationError("Invalid code")

        hass.services.async_register("alarmo", "arm", arm)
        monkeypatch.setattr(executor, "_ALARM_STATE_CHANGE_TIMEOUT_SECONDS", 0)
        monkeypatch.setattr(
            executor, "_alarmo_command_preflight",
            lambda *_args, **_kwargs: {
                "ready": False,
                "blocking_sensors": [{"entity_id": "binary_sensor.window"}],
                "blocking_sensor_count": 1,
            },
        )
        context = webhook._DisplayBridgeContext(hass, entry, {"command": "arm_home", "code": "9876"})
        blocked = await webhook._display_bridge_alarm_command(context)
        assert blocked["error"] == "not_ready_to_arm"
        assert not calls
        context.payload["force"] = True
        result = await webhook._display_bridge_alarm_command(context)
        assert calls == [True]
        assert result["error"] == "invalid_code"
        assert "9876" not in str(result)
        assert hass.states.get(entity).state == "disarmed"

    asyncio.run(run())


def test_alarm_service_completes_when_target_state_is_confirmed(tmp_path):
    async def run():
        hass, entry = setup_alarm_service(tmp_path)
        calls = []

        async def disarm(call):
            calls.append(call)
            hass.states.async_set("alarm_control_panel.home", "disarmed")

        hass.services.async_register("alarm_control_panel", "alarm_disarm", disarm)
        result = await executor.async_execute_alarm_command(hass, entry, "disarm", None)
        assert result["ok"] is True
        assert len(calls) == 1
        assert hass.states.get("alarm_control_panel.home").state == "disarmed"

    asyncio.run(run())


@pytest.mark.parametrize(
    "delay,effect,ok",
    [
        ("arming", "ignored", False),
        ("pending", "ignored", False),
        ("arming", "mode", True),
        ("pending", "armed", True),
    ],
)
def test_arming_during_a_delay_needs_a_visible_change(tmp_path, monkeypatch, delay, effect, ok):
    """A delay already running is no proof that a new arm command was accepted."""
    async def run():
        hass, entry = setup_alarm_service(tmp_path)
        entity = "alarm_control_panel.home"
        hass.states.async_set(entity, delay, {"arm_mode": "armed_home"})

        async def arm(_call):
            if effect == "mode":
                hass.states.async_set(entity, delay, {"arm_mode": "armed_away"})
            elif effect == "armed":
                hass.states.async_set(entity, "armed_away")

        hass.services.async_register("alarm_control_panel", "alarm_arm_away", arm)
        monkeypatch.setattr(executor, "_ALARM_STATE_CHANGE_TIMEOUT_SECONDS", 0)
        context = webhook._DisplayBridgeContext(hass, entry, {"command": "arm_away", "code": "1234"})
        result = await webhook._display_bridge_alarm_command(context)
        assert result["ok"] is ok
        if not ok:
            assert result["error"] == "invalid_code"

    asyncio.run(run())
