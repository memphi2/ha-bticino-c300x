"""Real HA dispatch must preserve callers and deny unauthorized device commands."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers.service import async_register_admin_service

from custom_components.bticino_c300x import service_authorization
from custom_components.bticino_c300x._api_calls import normalize_calls
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.services import (
    _C300XServiceHandlers,
    _register_base_services,
)


def setup_hass(tmp_path, monkeypatch, *, allowed=(), admin=False):
    hass = HomeAssistant(str(tmp_path))
    user = SimpleNamespace(
        is_admin=admin,
        permissions=SimpleNamespace(
            check_entity=lambda entity_id, _policy: entity_id in allowed,
        ),
    )
    hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
    api = SimpleNamespace(
        async_answer_doorbell_call=AsyncMock(), async_create_text_memo=AsyncMock(),
        async_doorbell_video_status=AsyncMock(return_value={}),
        async_set_doorstation_audio_level=AsyncMock(),
    )
    entry = SimpleNamespace(
        entry_id="test",
        data={
            "video_enabled": True, "station_id": "c300x-0123456789ab",
            "outdoor_units": {"default_unit": "20", "units": [{"id": "20", "where": "20", "default": True}]},
        },
        options={},
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(
            api=api,
            capabilities={"doorbell_call": {"supported": True}, "memos": {"supported": True, "text_write": True}},
            resources=SimpleNamespace(),
        ),
    )
    hass.config_entries = SimpleNamespace(
        async_entries=lambda _domain: [entry], async_loaded_entries=lambda _domain: [entry],
    )
    registry = SimpleNamespace(
        async_get_entity_id=lambda domain, _platform, unique: f"{domain}.{unique}",
        async_get=lambda _entity_id: SimpleNamespace(disabled_by=None),
    )
    monkeypatch.setattr(service_authorization.er, "async_get", lambda _hass: registry)
    _register_base_services(hass, _C300XServiceHandlers(hass))
    return hass, entry


@pytest.mark.parametrize("service", ["answer_call", "write_text_memo", "list_video_sources"])
def test_read_only_caller_cannot_control_device(tmp_path, monkeypatch, service):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch)
        try:
            data = {"text": "test"} if service == "write_text_memo" else {}
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN, service, data, blocking=True, context=Context(user_id="reader")
                )
            entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
            entry.runtime_data.api.async_create_text_memo.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_call_control_needs_control_of_the_media_camera(tmp_path, monkeypatch):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch, allowed={"camera.c300x-0123456789ab_doorbell_camera"})
        try:
            context = Context(user_id="controller")
            entry.runtime_data.api.async_video_sources = AsyncMock(return_value={"items": []})
            assert await hass.services.async_call(
                DOMAIN, "list_video_sources", {}, blocking=True, return_response=True, context=context,
            ) == {"items": []}
            await hass.services.async_call(
                DOMAIN, "answer_call", {"call_id": "0badc0de-3"}, blocking=True, context=context
            )
            # Memos have no control entity: owners only.
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN, "write_text_memo", {"text": "hi"}, blocking=True, context=context
                )
            entry.runtime_data.api.async_answer_doorbell_call.assert_awaited_once_with("0badc0de-3", unit=None)
            entry.runtime_data.api.async_create_text_memo.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("user_id,admin", [(None, False), ("owner", True)])
def test_owner_and_trusted_automation_can_control_calls(tmp_path, monkeypatch, user_id, admin):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch, admin=admin)
        try:
            await hass.services.async_call(
                DOMAIN, "answer_call", {}, blocking=True, context=Context(user_id=user_id)
            )
            entry.runtime_data.api.async_answer_doorbell_call.assert_awaited_once_with(None, unit=None)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_action_keeps_context_and_cannot_bypass_admin_check(tmp_path, monkeypatch):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch)
        try:
            target = AsyncMock()
            async_register_admin_service(hass, "test", "protected", target)
            entry.options["actions"] = {
                "protected": {"domain": "test", "service": "protected"}
            }
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN,
                    "run_action",
                    {"action_id": "protected"},
                    blocking=True,
                    context=Context(user_id="reader"),
                )
            target.assert_not_awaited()
            seen = []

            async def action(call):
                seen.append(call.context)

            hass.services.async_register("test", "allowed", action)
            entry.options["actions"]["allowed"] = {"domain": "test", "service": "allowed"}
            context = Context(user_id="controller")
            await hass.services.async_call(
                DOMAIN,
                "run_action",
                {"action_id": "allowed"},
                blocking=True,
                context=context,
            )
            assert seen == [context]
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_unknown_user_cannot_fall_back_to_trusted_automation(tmp_path, monkeypatch):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch)
        try:
            hass.auth.async_get_user.return_value = None
            with pytest.raises(UnknownUser):
                await hass.services.async_call(
                    DOMAIN, "answer_call", {}, blocking=True, context=Context(user_id="removed")
                )
            entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("case", [
    "door", "answered", "reader", "camera_only", "other_door_only", "disabled", "wrong_button", "other_platform",
    "wrong_unit", "wrong_call", "fallback", "pending", "ended", "view", "admin_wrong_button",
])
def test_unlock_call_requires_the_exact_door_and_confirmed_ring(tmp_path, monkeypatch, case):
    async def run():
        door = "button.renamed_gate"
        allowed = {"reader": set(), "camera_only": {"camera.c300x-0123456789ab_doorbell_camera"},
                   "other_door_only": {"button.other_gate"}}.get(case, {door})
        hass, entry = setup_hass(tmp_path, monkeypatch, allowed=allowed, admin=case.startswith("admin"))
        try:
            entry.domain = DOMAIN
            hass.config_entries.async_get_entry = lambda key: entry if key == entry.entry_id else None
            entity = SimpleNamespace(
                entity_id=door, domain="button", config_entry_id=entry.entry_id,
                platform="another" if case == "other_platform" else DOMAIN,
                disabled_by="user" if case == "disabled" else None,
                unique_id="c300x-0123456789ab_unit_22_1_" + ("light" if "wrong_button" in case else "door"),
            )
            registry = service_authorization.er.async_get(hass)
            registry.async_get = lambda key: entity if key == door else None
            data = {"entity_id": door, "unit": "22_1", "call_id": "0badc0de-3"}
            call = {"unit": data["unit"], "call_id": data["call_id"], "state": "ringing",
                    "kind": "ring", "attribution": "caller_frame"}
            if case == "wrong_unit":
                data["unit"] = "21"
            elif case == "wrong_call":
                data["call_id"] = "0badc0de-4"
            elif case in ("pending", "fallback"):
                call["attribution"] = "pending" if case == "pending" else "default_fallback"
            elif case == "view":
                call.update(kind="view", state="viewing")
            elif case in ("ended", "answered"):
                call["state"] = case
            entry.runtime_data.calls = C300XCallRegistry()
            entry.runtime_data.calls.set_calls(normalize_calls({"calls": [call], "current_call_id": call["call_id"]}))
            api = entry.runtime_data.api
            api.async_unlock_call = AsyncMock(return_value={"ok": True})
            api.async_unlock_outdoor_unit = AsyncMock()
            run_service = hass.services.async_call(
                DOMAIN, "unlock_call", data, blocking=True, context=Context(user_id="user"),
            )
            if case in ("door", "answered"):
                await run_service
                api.async_unlock_call.assert_awaited_once_with("22_1", "0badc0de-3")
            else:
                expected = Unauthorized if case in ("reader", "camera_only", "other_door_only") else ServiceValidationError
                with pytest.raises(expected):
                    await run_service
                api.async_unlock_call.assert_not_awaited()
            api.async_unlock_outdoor_unit.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("disabled", [True, False])
def test_missing_or_disabled_control_entity_denies_service(tmp_path, monkeypatch, disabled):
    async def run():
        hass, entry = setup_hass(tmp_path, monkeypatch, allowed={"camera.c300x-0123456789ab_doorbell_camera"})
        try:
            registry = service_authorization.er.async_get(hass)
            registry.async_get = lambda _id: SimpleNamespace(disabled_by="user") if disabled else None
            with pytest.raises(Unauthorized):
                await hass.services.async_call(
                    DOMAIN, "answer_call", {}, blocking=True, context=Context(user_id="controller")
                )
            entry.runtime_data.api.async_answer_doorbell_call.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())
