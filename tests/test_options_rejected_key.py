"""A key the station rejects in an options step is named, with where it is entered again."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import C300XAgentApiAuthError
from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED
from custom_components.bticino_c300x.runtime_auth import REAUTH_MAINTENANCE
from tests.test_audio_codec_options import _CodecApi
from tests.test_audio_codec_options import _entry as _codec_entry
from tests.test_audio_codec_options import _flow as _codec_flow
from tests.test_config_flow_camera_quality import _entry as _camera_entry
from tests.test_config_flow_camera_quality import _QualityApi
from tests.test_config_flow_helpers import _options_flow
from tests.test_options_display_menu import _entry as _plain_entry

RESOLUTION_SAVED = {"ok": True, "live_high": True, "ring_high": True}


class _Quality(_QualityApi):
    def __init__(self, read: Exception | None = None, write: Exception | None = None) -> None:
        super().__init__()
        self.read_error, self.write_error = read, write

    async def async_camera_quality(self, **changes: Any) -> dict[str, Any]:
        error = self.write_error if changes else self.read_error
        if error is not None:
            raise error
        return await super().async_camera_quality(**changes)


async def _submit(flow, step, values):
    result = await getattr(flow, step)(values)
    return await flow._finish_media() or result


def _codec(error: Exception, *, on_write: bool) -> tuple[Any, Any, dict[str, Any] | None]:
    api = _CodecApi(fail_write=error if on_write else False)
    if not on_write:
        async def status() -> dict[str, Any]:
            raise error
        api.async_audio_codec_status = status  # type: ignore[method-assign]
    entry = _codec_entry(api=api)
    return entry, lambda user_input: _submit(_codec_flow(entry), "async_step_audio_codec", user_input), (
        {"audio_codec": "pcmu"} if on_write else None)


def _camera(error: Exception, *, on_write: bool) -> tuple[Any, Any, dict[str, Any] | None]:
    entry = _camera_entry(_Quality(write=error) if on_write else _Quality(read=error))
    return entry, lambda user_input: _submit(_options_flow(entry), "async_step_camera_quality", user_input), (
        {"size": "688x480", "bitrate_kbps": 3000.0, "fps": 15.0} if on_write else None)


def _resolution(error: Exception, *, on_write: bool) -> tuple[Any, Any, dict[str, Any] | None]:
    entry = _plain_entry()
    entry.data[CONF_VIDEO_ENABLED] = True
    answers: list[Any] = [RESOLUTION_SAVED, RESOLUTION_SAVED, error] if on_write else [error]
    entry.runtime_data = SimpleNamespace(
        api=SimpleNamespace(async_video_resolution=AsyncMock(side_effect=answers)),
        capabilities={"maintenance": {
            "supported": True, "video_resolution_live": True, "video_resolution_ring": True,
        }},
    )
    return entry, lambda user_input: _submit(_options_flow(entry), "async_step_video_resolution", user_input), (
        {"live_view": "low", "doorbell_calls": "high"} if on_write else None)


STEPS = {
    "codec-read": (_codec, False, "cannot_connect"),
    "codec-write": (_codec, True, "audio_codec_failed"),
    "camera-read": (_camera, False, "cannot_connect"),
    "camera-write": (_camera, True, "camera_quality_failed"),
    "resolution-read": (_resolution, False, "cannot_connect"),
    "resolution-write": (_resolution, True, "camera_quality_failed"),
}


CALLS = ("async_audio_codec_status", "async_apply_audio_codec", "async_restore_audio_codec",
         "async_camera_quality", "async_video_resolution")


def _reload() -> SimpleNamespace:
    """A new runtime with a new client, whose key the station accepts."""

    return SimpleNamespace(api=SimpleNamespace(async_validate_maintenance_auth=AsyncMock(return_value={"ok": True})))


def _unload_on_failure(entry: Any, reload: bool = False) -> None:
    """The entry is unloaded, or reloaded, while the failing request runs."""

    api = entry.runtime_data.api
    for name in CALLS:
        call = getattr(api, name, None)
        if call is None:
            continue

        async def failing(*args: Any, _call: Any = call, **kwargs: Any) -> Any:
            try:
                return await _call(*args, **kwargs)
            except C300XAgentApiAuthError:
                if reload:
                    entry.runtime_data = _reload()
                else:
                    del entry.runtime_data
                raise

        setattr(api, name, failing)


def _run(step: str, error: Exception, key_check_rejects: bool, *, unload: bool = False,
         reload: bool = False, reload_in_check: bool = False) -> tuple[dict[str, Any], list[Any], list[str]]:
    build, on_write, _ = STEPS[step]
    entry, open_step, user_input = build(error, on_write=on_write)
    if unload or reload:
        _unload_on_failure(entry, reload)

    checks: list[str] = []

    async def check_key() -> dict[str, Any]:
        checks.append("old client")
        if reload_in_check:
            entry.runtime_data = _reload()
        if key_check_rejects:
            raise C300XAgentApiAuthError(maintenance=True)
        return {"ok": True}

    api = entry.runtime_data.api
    api.async_validate_maintenance_auth = check_key
    reauths: list[Any] = []
    entry.async_start_reauth = lambda hass, data=None: reauths.append(data)
    return asyncio.run(open_step(user_input)), reauths, checks


@pytest.mark.parametrize("step", list(STEPS))
def test_a_rejected_maintenance_key_is_named_and_asked_for_again(step) -> None:
    form, reauths, _ = _run(step, C300XAgentApiAuthError(maintenance=True), key_check_rejects=True)
    assert form["errors"] == {"base": "maintenance_key_rejected"}
    assert reauths == [{REAUTH_MAINTENANCE: True}]


@pytest.mark.parametrize("step", list(STEPS))
def test_maintenance_that_is_not_permitted_keeps_the_steps_own_text(step) -> None:
    """A maintenance 403 whose key the station accepts is no key problem."""

    form, reauths, _ = _run(step, C300XAgentApiAuthError(maintenance=True), key_check_rejects=False)
    assert form["errors"] == {"base": STEPS[step][2]}
    assert reauths == []


@pytest.mark.parametrize("step", list(STEPS))
def test_a_rejected_access_key_is_named(step) -> None:
    form, reauths, _ = _run(step, C300XAgentApiAuthError(), key_check_rejects=True)
    assert form["errors"] == {"base": "access_key_rejected"}
    assert reauths == []


@pytest.mark.parametrize("step", list(STEPS))
def test_an_entry_unloaded_meanwhile_keeps_the_steps_own_text(step) -> None:
    form, reauths, checks = _run(step, C300XAgentApiAuthError(maintenance=True), key_check_rejects=True,
                                 unload=True)
    assert form["errors"] == {"base": STEPS[step][2]}
    assert reauths == []
    # The old client's key is never checked.
    assert checks == []


def _client_error(status: int, body: str, path: str) -> C300XAgentApiAuthError:
    """The exception the API client raises for this answer of the agent."""

    client = C300XAgentApi(object(), "http://agent.local:8091", "token")  # type: ignore[arg-type]
    with pytest.raises(C300XAgentApiAuthError) as raised:
        client._raise_for_agent_status(status, body, path)
    return raised.value


def test_the_agents_403_for_a_wrong_maintenance_key_reaches_the_form_as_such() -> None:
    error = _client_error(403, '{"ok":false,"error":"maintenance_unauthorized"}',
                          "/api/v1/maintenance/audio-codec/actions/apply")
    form, reauths, _ = _run("codec-write", error, key_check_rejects=True)
    assert form["errors"] == {"base": "maintenance_key_rejected"}
    assert reauths == [{REAUTH_MAINTENANCE: True}]


@pytest.mark.parametrize("step", list(STEPS))
def test_a_rejected_access_key_never_checks_the_maintenance_key(step) -> None:
    error = _client_error(401, '{"ok":false,"error":"unauthorized"}', "/api/v1/maintenance/audio-codec")
    build, on_write, _ = STEPS[step]
    entry, open_step, user_input = build(error, on_write=on_write)
    check = AsyncMock(return_value={"ok": True})
    entry.runtime_data.api.async_validate_maintenance_auth = check
    entry.async_start_reauth = lambda hass, data=None: None
    form = asyncio.run(open_step(user_input))
    assert form["errors"] == {"base": "access_key_rejected"}
    check.assert_not_awaited()


@pytest.mark.parametrize("step", list(STEPS))
def test_an_entry_reloaded_meanwhile_keeps_the_steps_own_text(step) -> None:
    """The old client's key is no longer in use: no key check, no reauth."""

    form, reauths, checks = _run(step, C300XAgentApiAuthError(maintenance=True), key_check_rejects=True,
                                 reload=True)
    assert form["errors"] == {"base": STEPS[step][2]}
    assert reauths == []
    # The old client's key is never checked.
    assert checks == []


@pytest.mark.parametrize("step", list(STEPS))
def test_an_entry_reloaded_during_the_key_check_starts_no_reauth(step) -> None:
    form, reauths, checks = _run(step, C300XAgentApiAuthError(maintenance=True), key_check_rejects=True,
                                 reload_in_check=True)
    assert form["errors"] == {"base": STEPS[step][2]}
    assert reauths == []
    assert checks == ["old client"]
