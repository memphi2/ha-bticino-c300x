"""Native monitor notifications and bounded extended alerts."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant import config_entries, loader
from homeassistant.components import notify as ha_notify
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import entity_component

from custom_components.bticino_c300x import display_notifications, notify
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.data import C300XRuntimeResources
from custom_components.bticino_c300x.display_notifications import (
    async_notification_action,
    notification_payload,
)
from custom_components.bticino_c300x.runtime_manager import _entry_platforms
from custom_components.bticino_c300x.schema_compat import vol
from custom_components.bticino_c300x.services import async_setup_services
from tests.test_identity_migration_registries import _entry, _hass


def monitor(hass, key, capability=True):
    entry = _entry(hass, {"station_id": key, "device_ui_enabled": True}, 2)
    entry.runtime_data = SimpleNamespace(
        capabilities={"display_alerts": capability},
        api=SimpleNamespace(async_send_display_alert=AsyncMock()),
        display_notifications=None, resources=C300XRuntimeResources(),
    )
    entry._async_set_state(hass, config_entries.ConfigEntryState.LOADED, None)
    return entry


@asynccontextmanager
async def notify_context(tmp_path, monkeypatch, *, capability=True):
    hass = HomeAssistant(str(tmp_path))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    monkeypatch.setattr(display_notifications, "async_schedule_display_bridge_notify", lambda *a, **kw: None)
    entry = monitor(hass, "front", capability)

    await async_setup_services(hass)
    try:
        yield hass, entry
    finally:
        await entry._async_process_on_unload(hass)
        entry.runtime_data.resources.close()
        await hass.async_block_till_done()
        await hass.async_stop()


async def send(hass, entry, *, data=None, **kwargs):
    await hass.services.async_call(
        DOMAIN, "send_alert", {"message": "Test message", **kwargs, **(data or {})}, blocking=True,
    )


def test_native_notify_per_monitor(tmp_path, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        monkeypatch.setattr(display_notifications, "async_schedule_display_bridge_notify", lambda *a, **kw: None)
        first, second = monitor(hass, "front"), monitor(hass, "garden")
        try:
            assert await ha_notify.async_setup(hass, {})
            component = hass.data[ha_notify.DATA_COMPONENT]
            await async_setup_services(hass)
            monkeypatch.setattr(entity_component, "async_prepare_setup_platform", AsyncMock(return_value=notify))
            for entry in (first, second):
                assert "notify" in _entry_platforms(entry, entry.runtime_data.capabilities)
                await ha_notify.async_setup_entry(hass, entry)
                assert any(item._entry is entry for item in component.entities)
            entities = list(component.entities)
            assert len(entities) == 2 and entities[0].unique_id != entities[1].unique_id
            assert not any(name.startswith(DOMAIN) for name in hass.services.async_services()["notify"])
            entity = next(item for item in entities if item._entry is second)
            data = {"entity_id": entity.entity_id, "message": "Test", "title": "Garden"}
            hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(
                is_admin=False, permissions=SimpleNamespace(check_entity=lambda *_: True),
            )))
            with pytest.raises(Unauthorized):
                await hass.services.async_call("notify", "send_message", data, blocking=True, context=Context(user_id="control"))
            second.runtime_data.api.async_send_display_alert.assert_not_awaited()
            await hass.services.async_call("notify", "send_message", data, blocking=True)
            first.runtime_data.api.async_send_display_alert.assert_not_awaited()
            api = second.runtime_data.api.async_send_display_alert
            api.assert_awaited_once()
            assert api.call_args.args[0]["title"] == "Garden"
            assert api.call_args.args[0]["wake_duration"] == 30
            assert entity.state is not None
            await hass.services.async_call(DOMAIN, "send_alert", {**data, "wake_duration": 0}, blocking=True)
            assert api.await_count == 2 and api.call_args.args[0]["wake_duration"] == 0
            await ha_notify.async_unload_entry(hass, second)
            assert component.get_entity(entity.entity_id) is None
            await ha_notify.async_setup_entry(hass, second)
            assert component.get_entity(entity.entity_id).unique_id == entity.unique_id
            for entry in (first, second):
                await ha_notify.async_unload_entry(hass, entry)
                assert not any(item._entry is entry for item in component.entities)
        finally:
            for entry in (first, second):
                entry.runtime_data.resources.close()
            await hass.async_stop()
    asyncio.run(run())


@pytest.mark.parametrize("caller", ["reader", "controller", "unknown"])
def test_notify_rejects_unprivileged_callers_before_storage_or_delivery(
    tmp_path, monkeypatch, caller,
):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            user = None if caller == "unknown" else SimpleNamespace(
                is_admin=False,
                permissions=SimpleNamespace(check_entity=lambda *_: caller == "controller"),
            )
            hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
            with pytest.raises(UnknownUser if caller == "unknown" else Unauthorized):
                await hass.services.async_call(
                    DOMAIN, "send_alert",
                    {"message": "Test", "severity": "error", "sound_duration": 300, "wake_duration": 300},
                    blocking=True, context=Context(user_id=caller),
                )
            hass.auth.async_get_user.assert_awaited_once_with(caller)
            assert entry.runtime_data.display_notifications is None
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("user_id", [None, "admin"])
def test_notify_preserves_admin_and_context_free_automation_access(
    tmp_path, monkeypatch, user_id,
):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            hass.auth = SimpleNamespace(
                async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True)),
            )
            await hass.services.async_call(
                DOMAIN, "send_alert",
                {"message": "Test", "severity": "warning"},
                blocking=True, context=Context(user_id=user_id),
            )
            entry.runtime_data.api.async_send_display_alert.assert_awaited_once()
            assert len(notification_payload(entry)) == 1
            if user_id is None:
                hass.auth.async_get_user.assert_not_awaited()
            else:
                hass.auth.async_get_user.assert_awaited_once_with(user_id)
    asyncio.run(run())


@pytest.mark.parametrize("severity,sound,priority", [("info", 30, "normal"), ("warning", 30, "important"), ("error", 30, "urgent")])
def test_standard_notify_payload_replacement_and_ack(tmp_path, monkeypatch, severity, sound, priority):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            await send(hass, entry, data={"severity": severity, "notification_id": "notice"})
            api = entry.runtime_data.api.async_send_display_alert
            first = api.call_args.args[0]
            assert first == {
                "id": first["id"], "notification_id": "notice", "revision": first["revision"],
                "severity": severity, "title": "Home Assistant", "message": "Test message",
                "wake_duration": 30, "sound_duration": sound, "expires_in": 3600,
            }
            assert re.fullmatch("[0-9a-f]{32}", first["id"])
            assert re.fullmatch("[0-9a-f]{32}", first["revision"])
            assert notification_payload(entry)[0]["priority"] == priority
            assert notification_payload(entry)[0]["revision"] == first["revision"]
            await send(hass, entry, title="Replacement", data={"notification_id": "notice", "wake_duration": 0, "sound_duration": 0, "expires_in": 1})
            current = api.call_args.args[0]
            assert current["revision"] != first["revision"]
            assert current["id"] != first["id"]
            assert current["wake_duration"] == current["sound_duration"] == 0
            assert current["expires_in"] == 1
            assert len(notification_payload(entry)) == 1
            with pytest.raises(ValueError, match="stale_notification"):
                await async_notification_action(hass, entry, "notice", json.dumps({"revision": first["revision"], "action_id": None}))
            assert await async_notification_action(hass, entry, "notice", json.dumps({"revision": current["revision"], "action_id": None})) == {"ok": True}
            assert notification_payload(entry) == []
            assert api.await_count == 2
    asyncio.run(run())


@pytest.mark.parametrize("bad", [
    {"severity": "urgent"}, {"severity": True}, {"severity": []},
    {"wake_duration": -1}, {"wake_duration": 301}, {"wake_duration": True},
    {"wake_duration": "30"}, {"wake_duration": 1.5}, {"wake_duration": None},
    {"sound_duration": -1}, {"sound_duration": 301}, {"sound_duration": False},
    {"sound_duration": "30"}, {"sound_duration": 1.0},
    {"expires_in": 0}, {"expires_in": 604801}, {"expires_in": True}, {"expires_in": "30"},
    {"notification_id": "Upper"}, {"notification_id": "x" * 65}, {"notification_id": "../a"},
    {"url": "https://example.com"}, {"audio_file": "/tmp/beep.wav"},
    {"entity_id": []}, {"device_id": []},
    {"command": "beep"}, {"actions": []}, {"data": {"title": "nested"}},
])
def test_invalid_data_has_no_storage_or_transport_effect(tmp_path, monkeypatch, bad):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            with pytest.raises((ServiceValidationError, vol.Invalid)):
                await send(hass, entry, data=bad)
            assert entry.runtime_data.display_notifications is None
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("bad", [{"title": ""}, {"title": " "}, {"title": "x" * 81}, {"message": ""}, {"target": ["another"]}])
def test_invalid_standard_fields(tmp_path, monkeypatch, bad):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            with pytest.raises((ServiceValidationError, vol.Invalid)):
                await send(hass, entry, **bad)
            assert entry.runtime_data.display_notifications is None
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
    asyncio.run(run())


def test_a_long_message_reaches_the_display_shortened(tmp_path, monkeypatch):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            await send(hass, entry, message="m" * 585)
            payload = entry.runtime_data.api.async_send_display_alert.call_args.args[0]
            assert payload["message"] == "m" * 499 + "\u2026"
            assert notification_payload(entry)[0]["message"] == payload["message"]
    asyncio.run(run())


@pytest.mark.parametrize("capability", [False, None, 1, "true", {"supported": True}])
def test_available_service_requires_boolean_capability_before_storage(tmp_path, monkeypatch, capability):
    async def run():
        async with notify_context(tmp_path, monkeypatch, capability=capability) as (hass, entry):
            assert hass.services.has_service(DOMAIN, "send_alert")
            with pytest.raises(ServiceValidationError, match="display alerts are not available"):
                await send(hass, entry)
            assert entry.runtime_data.display_notifications is None
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            entry.runtime_data.capabilities["display_alerts"] = True
            await send(hass, entry)
            entry.runtime_data.api.async_send_display_alert.assert_awaited_once()
    asyncio.run(run())


def test_failed_delivery_keeps_notice_without_retry(tmp_path, monkeypatch):
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            api = entry.runtime_data.api.async_send_display_alert
            api.side_effect = C300XAgentApiConnectionError("display_alerts_gui_unavailable")
            with pytest.raises(HomeAssistantError, match="wake and sound are not confirmed"):
                await send(hass, entry)
            api.assert_awaited_once()
            assert len(notification_payload(entry)) == 1
    asyncio.run(run())


def test_explicit_maximum_bounds_and_default_ids(tmp_path, monkeypatch):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            await send(hass, entry, title="t" * 80, message="m" * 500, data={
                "notification_id": "n" * 64, "wake_duration": 300,
                "sound_duration": 300, "expires_in": 604800,
            })
            payload = entry.runtime_data.api.async_send_display_alert.call_args.args[0]
            assert payload["title"] == "t" * 80
            assert payload["message"] == "m" * 500
            assert payload["notification_id"] == "n" * 64
            assert payload["wake_duration"] == payload["sound_duration"] == 300
            assert payload["expires_in"] == 604800
            await send(hass, entry)
            generated = entry.runtime_data.api.async_send_display_alert.call_args.args[0]
            assert re.fullmatch("[a-f0-9]{32}", generated["notification_id"])
            assert generated["notification_id"] != generated["id"]
    asyncio.run(run())


def test_unload_cancels_pending_delivery(tmp_path, monkeypatch):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            started, stopped = asyncio.Event(), asyncio.Event()

            async def wait_for_native(payload):
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.set()

            api = entry.runtime_data.api.async_send_display_alert
            api.side_effect = wait_for_native
            task = asyncio.create_task(send(hass, entry))
            await asyncio.wait_for(started.wait(), 1)
            await entry._async_process_on_unload(hass)
            with pytest.raises(asyncio.CancelledError):
                await task
            assert stopped.is_set()
            api.assert_awaited_once()
            assert not hass.services.has_service("notify", "bticino_c300x_front_door")
    asyncio.run(run())


@asynccontextmanager
async def speech_context(
    tmp_path, monkeypatch, *, announcements=True, speaker="media_player.front_door_speaker",
    speaker_state="idle",
):
    """Notify with a speaker entity, a text-to-speech stand-in and a recording player."""

    from custom_components.bticino_c300x import notify_speech
    from tests.test_config_flow_speech import use_tts_stand_in

    spoken = []

    def generate(hass, message, engine=None, language=None):
        if engine == "tts.missing":
            raise HomeAssistantError("Invalid TTS provider selected")
        return f"media-source://tts/{engine or 'default'}?message={message}&language={language}"

    use_tts_stand_in(monkeypatch, generate)
    monkeypatch.setattr(notify_speech.er, "async_get", lambda _hass: SimpleNamespace(
        async_get_entity_id=lambda domain, platform, unique_id: speaker))
    async with notify_context(tmp_path, monkeypatch) as (hass, entry):
        entry.runtime_data.capabilities["announcements"] = {"supported": announcements}
        if speaker is not None:
            hass.states.async_set(speaker, speaker_state)

        async def play(call):
            spoken.append(dict(call.data))

        hass.services.async_register("media_player", "play_media", play)
        yield hass, entry, spoken


def test_disabled_monitor_refuses_even_speech_only(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            hass.config_entries.async_update_entry(entry, options={"device_ui_enabled": False})
            assert "notify" not in _entry_platforms(entry, entry.runtime_data.capabilities)
            with pytest.raises(ServiceValidationError, match="not enabled"):
                await send(hass, entry, data={"tts": True})
            assert not spoken
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
    asyncio.run(run())


def test_no_switches_show_the_message_and_speak_nothing(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            await send(hass, entry)
            assert entry.runtime_data.api.async_send_display_alert.await_count == 1
            assert spoken == []
    asyncio.run(run())


def test_tts_alone_only_speaks_the_message(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            await send(hass, entry, title="Not spoken",
                       data={"tts": True, "tts_engine": "tts.piper", "language": "de"})
            assert spoken == [{
                "entity_id": "media_player.front_door_speaker",
                # As the engine names the language.
                "media_content_id": "media-source://tts/tts.piper?message=Test message&language=de_DE",
                "media_content_type": "music", "announce": True,
            }]
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            assert notification_payload(entry) == []
    asyncio.run(run())


def test_led_alone_stores_without_effects(tmp_path, monkeypatch):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            entry.runtime_data.capabilities = {"memo_led": True}
            for conflict, reason in (
                ({"wake_duration": 1}, "need display"), ({"sound_duration": 1}, "need display"),
                ({"tts_engine": "tts.piper"}, "need tts"), ({"language": "de"}, "need tts"),
            ):
                with pytest.raises(ServiceValidationError, match=reason):
                    await send(hass, entry, data={"led": True, **conflict})
            assert notification_payload(entry) == []
            options = {"led": True, "notification_id": "door", "severity": "warning"}
            await send(hass, entry, data=options)
            first, = notification_payload(entry)
            await send(hass, entry, data={**options, "wake_duration": 0, "sound_duration": 0})
            replacement, = notification_payload(entry)
            assert first["revision"] != replacement["revision"]
            assert (replacement["id"], replacement["priority"]) == ("door", "important")
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("capabilities", [{}, {"memo_led": False}, {"memo_led": 1}])
def test_led_requires_advertised_support_before_storage(tmp_path, monkeypatch, capabilities):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            entry.runtime_data.capabilities.update(capabilities)
            with pytest.raises(ServiceValidationError, match="reports no memo LED"):
                await send(hass, entry, data={"led": True})
            assert entry.runtime_data.display_notifications is None
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            await send(hass, entry)
            entry.runtime_data.api.async_send_display_alert.assert_awaited_once()
    asyncio.run(run())


def test_display_and_tts_show_the_message_without_tone_and_speak_it(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            await send(hass, entry, data={"display": True, "tts": True})
            alert = entry.runtime_data.api.async_send_display_alert.call_args.args[0]
            assert (alert["message"], alert["sound_duration"], alert["wake_duration"]) == ("Test message", 0, 30)
            assert [item["media_content_id"] for item in spoken] == [
                "media-source://tts/default?message=Test message&language=None"]
            # The tone would hold the speaker the speech needs: the speech wins.
            await send(hass, entry, data={"display": True, "tts": True, "sound_duration": 5, "wake_duration": 20})
            alert = entry.runtime_data.api.async_send_display_alert.call_args.args[0]
            assert (alert["sound_duration"], alert["wake_duration"]) == (0, 20)
            assert len(spoken) == 2
            await send(hass, entry, data={"display": True, "tts": True, "sound_duration": 0})
            assert entry.runtime_data.api.async_send_display_alert.call_args.args[0]["sound_duration"] == 0
            assert entry.runtime_data.api.async_send_display_alert.await_count == 3
    asyncio.run(run())


@pytest.mark.parametrize("options", [
    {"announcements": False}, {"speaker": None}, {"speaker_state": "unavailable"},
], ids=["no announcements", "no speaker entity", "speaker unavailable"])
@pytest.mark.parametrize("mode", [{"tts": True}, {"display": True, "tts": True}], ids=["tts", "display and tts"])
def test_nothing_is_shown_when_the_speaker_cannot_be_used(tmp_path, monkeypatch, options, mode):
    async def run():
        async with speech_context(tmp_path, monkeypatch, **options) as (hass, entry, spoken):
            with pytest.raises(ServiceValidationError, match="can speak|speaker"):
                await send(hass, entry, data=mode)
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            assert notification_payload(entry) == [] and spoken == []
    asyncio.run(run())


@pytest.mark.parametrize("mode", [{"tts": True}, {"display": True, "tts": True}], ids=["tts", "display and tts"])
def test_missing_text_to_speech_engine_is_named_and_nothing_is_shown(tmp_path, monkeypatch, mode):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            with pytest.raises(ServiceValidationError, match="text-to-speech engine"):
                await send(hass, entry, data={**mode, "tts_engine": "tts.missing"})
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            assert notification_payload(entry) == [] and spoken == []
    asyncio.run(run())


def test_display_and_tts_still_speak_when_the_display_did_not_confirm(tmp_path, monkeypatch):
    from custom_components.bticino_c300x.api_errors import C300XAgentApiError

    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            entry.runtime_data.api.async_send_display_alert.side_effect = C300XAgentApiError("lost")
            with pytest.raises(HomeAssistantError, match="not confirmed"):
                await send(hass, entry, data={"display": True, "tts": True})
            assert len(spoken) == 1
    asyncio.run(run())


def test_a_named_engine_does_not_take_the_language_saved_for_another(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            hass.config_entries.async_update_entry(entry, options={**entry.options, "tts_engine": "tts.piper", "tts_language": "de_DE"})
            await send(hass, entry, data={"tts": True, "tts_engine": "tts.cloud"})
            assert [item["media_content_id"] for item in spoken] == [
                "media-source://tts/tts.cloud?message=Test message&language=None"]
    asyncio.run(run())


@pytest.mark.parametrize("mode", [{"tts": True}, {"display": True, "tts": True}], ids=["tts", "display and tts"])
def test_a_language_the_engine_cannot_speak_is_named_and_nothing_is_shown(tmp_path, monkeypatch, mode):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            with pytest.raises(ServiceValidationError, match="cannot speak the language 'fr'"):
                await send(hass, entry, data={**mode, "tts_engine": "tts.piper", "language": "fr"})
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            assert notification_payload(entry) == [] and spoken == []
    asyncio.run(run())


@pytest.mark.parametrize("bad", [
    {"mode": "speech"}, {"mode": True}, {"tts": True, "tts_engine": ""},
    {"tts": True, "language": 5}, {"tts": True, "volume": 50},
])
def test_invalid_speech_data_has_no_effect(tmp_path, monkeypatch, bad):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            with pytest.raises((ServiceValidationError, vol.Invalid)):
                await send(hass, entry, data=bad)
            entry.runtime_data.api.async_send_display_alert.assert_not_awaited()
            assert notification_payload(entry) == [] and spoken == []
    asyncio.run(run())


def test_spoken_notification_uses_the_engine_and_language_of_the_settings(tmp_path, monkeypatch):
    async def run():
        async with speech_context(tmp_path, monkeypatch) as (hass, entry, spoken):
            hass.config_entries.async_update_entry(entry, options={**entry.options, "tts_engine": "tts.piper", "tts_language": "de"})
            await send(hass, entry, data={"tts": True})
            # What the call names comes before the settings.
            await send(hass, entry, data={"tts": True, "tts_engine": "tts.cloud", "language": "en"})
            assert [item["media_content_id"] for item in spoken] == [
                "media-source://tts/tts.piper?message=Test message&language=de_DE",
                "media-source://tts/tts.cloud?message=Test message&language=en-US",
            ]
    asyncio.run(run())



def test_c100x_alerts_carry_no_tone(tmp_path, monkeypatch):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            alerts = entry.runtime_data.api.async_send_display_alert
            await send(hass, entry)
            assert alerts.call_args.args[0]["sound_duration"] == 30  # C300X default unchanged
            entry.runtime_data.capabilities["c100x_display"] = {"supported": True, "alert_sound": False}
            await send(hass, entry)
            assert alerts.call_args.args[0]["sound_duration"] == 0
            with pytest.raises(ServiceValidationError, match="plays no alert tone"):
                await send(hass, entry, data={"sound_duration": 30})
            assert alerts.await_count == 2
            await send(hass, entry, data={"sound_duration": 0, "wake_duration": 10})
            assert alerts.call_args.args[0]["sound_duration"] == 0
    asyncio.run(run())
