"""The station's audio codec is a setting under Video and audio, not a select entity."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x import select as select_platform
from custom_components.bticino_c300x.api import C300XAgentApi, C300XAgentApiError
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_INSTALL_PCMU_PENDING,
    CONF_VIDEO_ENABLED,
)
from custom_components.bticino_c300x.device_profile import setup_profile
from tests.test_config_flow_helpers import _options_flow

FW_1_7_19 = {"model": "C300X", "display_kind": "qt4_ondisk", "firmware": "1.7.19"}
FW_2_0_2 = {"model": "C300X", "display_kind": "qt4_ondisk", "firmware": "2.0.2"}
FW_3_0_6 = {"model": "C300X", "display_kind": "qt5_rcc", "firmware": "3.0.6"}
C100X_1_5_8 = {"model": "C100X", "display_kind": "qt5_ondisk", "firmware": "1.5.8"}
TEXTS = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"


class _CodecApi:
    """The agent's codec routes: the files hold one codec, the station runs another until it restarts."""

    def __init__(self, *, running: str = "speex", configured: str | None = None, reboots: bool = True,
                 fail_read: bool = False, fail_write: bool | Exception = False) -> None:
        self.running = running
        self.configured = configured or running
        self.reboots = reboots
        self.fail_read = fail_read
        self.fail_write = fail_write
        self.writes: list[tuple[str, bool]] = []

    def _body(self, **extra: Any) -> dict[str, Any]:
        return {"ok": True, "supported": True, "state": self.running, "configured_state": self.configured,
                "running_state": self.running, "reboot_required": self.configured != self.running, **extra}

    async def async_audio_codec_status(self) -> dict[str, Any]:
        if self.fail_read:
            raise C300XAgentApiError("offline")
        return self._body()

    async def _write(self, action: str, codec: str, reboot: bool) -> dict[str, Any]:
        self.writes.append((action, reboot))
        if isinstance(self.fail_write, Exception):
            raise self.fail_write
        if self.fail_write:
            raise C300XAgentApiError("device agent returned HTTP 500: audio_codec_apply_failed")
        self.configured = codec
        required = self.configured != self.running
        return self._body(changed=True, rebooting=reboot and required and self.reboots)

    async def async_apply_audio_codec(self, *, reboot: bool = True) -> dict[str, Any]:
        return await self._write("apply", "pcmu", reboot)

    async def async_restore_audio_codec(self, *, reboot: bool = True) -> dict[str, Any]:
        return await self._write("restore", "speex", reboot)


def _entry(info: dict[str, Any] = FW_1_7_19, api: _CodecApi | None = None, *, advertised: bool = True,
           marked: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        entry_id="entry-1",
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
              CONF_VIDEO_ENABLED: True, "station_id": "c300x-0123456789ab",
              **({CONF_INSTALL_PCMU_PENDING: True} if marked else {})},
        options={},
        runtime_data=SimpleNamespace(
            agent_info=dict(info), qml_patch_status={},
            capabilities={"maintenance": {"supported": True, "audio_codec_apply": advertised}},
            api=api or _CodecApi(), event_state=SimpleNamespace(audio_codec=None),
        ),
    )


def _flow(entry: SimpleNamespace) -> Any:
    flow = _options_flow(entry)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return flow


def _media_menu(entry: SimpleNamespace) -> list[str]:
    return asyncio.run(_flow(entry).async_step_video_audio())["menu_options"]


def _step(entry: SimpleNamespace, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    return asyncio.run(_flow(entry).async_step_audio_codec(user_input))


@pytest.mark.parametrize("info", [FW_1_7_19, FW_2_0_2], ids=["1.7.19", "2.0.2"])
def test_the_setting_is_offered_on_the_qt4_firmwares(info) -> None:
    assert setup_profile(info).has_codec_choice
    menu = _media_menu(_entry(info))
    assert menu[:2] == ["features", "audio_codec"]


@pytest.mark.parametrize("info", [FW_3_0_6, C100X_1_5_8], ids=["3.0.6", "c100x"])
def test_the_setting_is_not_offered_where_the_station_has_no_choice(info) -> None:
    """3.0.6 runs PCMU from the factory; a C100X stays on Speex."""

    assert not setup_profile(info).has_codec_choice
    api = _CodecApi()
    entry = _entry(info, api)
    assert "audio_codec" not in _media_menu(entry)
    # Reached anyway: back to the menu, nothing read or written.
    result = _step(entry, {"audio_codec": "pcmu"})
    assert (result["type"], result["step_id"]) == ("menu", "video_audio")
    assert api.writes == []


def test_the_setting_needs_the_agents_codec_switch() -> None:
    assert "audio_codec" not in _media_menu(_entry(advertised=False))


@pytest.mark.parametrize("info", [FW_1_7_19, FW_2_0_2, FW_3_0_6, C100X_1_5_8])
def test_no_codec_select_entity_exists(info) -> None:
    assert not hasattr(select_platform, "C300XAudioCodecSelect")
    entry = _entry(info)
    added: list[Any] = []
    asyncio.run(select_platform.async_setup_entry(SimpleNamespace(), entry, added.extend))
    assert all(getattr(entity, "_attr_translation_key", None) != "audio_codec" for entity in added)


def test_the_form_starts_from_the_codec_on_the_station() -> None:
    form = _step(_entry(api=_CodecApi(running="pcmu")))
    assert (form["step_id"], form["errors"]) == ("audio_codec", {})
    assert form["data_schema"]({}) == {"audio_codec": "pcmu"}
    assert form["description_placeholders"]["running"] == "PCMU"


def test_a_codec_waiting_for_its_restart_is_the_default_and_the_running_one_is_named() -> None:
    entry = _entry(api=_CodecApi(running="speex", configured="pcmu"))
    entry.runtime_data.event_state.audio_codec = "speex"
    form = _step(entry)
    assert form["data_schema"]({}) == {"audio_codec": "pcmu"}
    assert form["description_placeholders"]["running"] == "Speex"
    # Speex no longer runs after that restart.
    assert entry.runtime_data.event_state.audio_codec is None


@pytest.mark.parametrize(
    ("running", "chosen", "write"),
    [("speex", "pcmu", ("apply", True)), ("pcmu", "speex", ("restore", True))],
)
def test_a_changed_codec_is_written_with_one_restart(running, chosen, write) -> None:
    api = _CodecApi(running=running)
    entry = _entry(api=api)
    entry.runtime_data.event_state.audio_codec = running
    result = _step(entry, {"audio_codec": chosen})
    assert (result["type"], result["step_id"]) == ("menu", "video_audio")
    assert api.writes == [write]
    # The codec runs only after the restart: the cache no longer claims the old one.
    assert entry.runtime_data.event_state.audio_codec is None
    # Nothing of it is kept in the entry.
    assert "audio_codec" not in entry.options and "audio_codec" not in entry.data


def test_the_same_codec_writes_nothing() -> None:
    api = _CodecApi(running="pcmu")
    entry = _entry(api=api)
    result = _step(entry, {"audio_codec": "pcmu"})
    assert (result["type"], result["step_id"]) == ("menu", "video_audio")
    assert api.writes == []
    assert entry.runtime_data.event_state.audio_codec == "pcmu"


@pytest.mark.parametrize(("chosen", "writes"), [("pcmu", [("apply", True)]), ("speex", [])])
def test_a_choice_drops_the_pcmu_switch_a_new_installation_still_owes(chosen, writes) -> None:
    """Also confirming the Speex the station runs: the user chose it."""

    api = _CodecApi()
    entry = _entry(api=api, marked=True)
    _step(entry, {"audio_codec": chosen})
    assert CONF_INSTALL_PCMU_PENDING not in entry.data
    assert api.writes == writes


def test_opening_the_form_keeps_the_pcmu_switch_a_new_installation_owes() -> None:
    entry = _entry(marked=True)
    _step(entry)
    assert entry.data[CONF_INSTALL_PCMU_PENDING] is True


def test_a_failed_write_keeps_the_form_with_the_choice() -> None:
    api = _CodecApi(fail_write=True)
    form = _step(_entry(api=api), {"audio_codec": "pcmu"})
    assert form["errors"] == {"base": "audio_codec_failed"}
    assert form["data_schema"]({}) == {"audio_codec": "pcmu"}


def _agent_answer(status: int, body: str, action: str) -> Exception:
    """The exception the API client raises for this answer of the agent."""

    api = C300XAgentApi(object(), "http://agent.local:8091", "token")  # type: ignore[arg-type]
    try:
        api._raise_for_agent_status(status, body, f"/api/v1/maintenance/audio-codec/actions/{action}")
    except C300XAgentApiError as err:
        return err
    raise AssertionError("no error raised")


@pytest.mark.parametrize(
    ("status", "body", "running", "chosen", "error"),
    [
        # Another maintenance job runs (update, restart, SSH): rejected before any write.
        (409, '{"ok":false,"error":"maintenance_busy"}', "speex", "pcmu", "audio_codec_busy"),
        # The agent's model check does not match: no maintenance write at all.
        (409, '{"ok":false,"error":"device_model_incompatible"}', "speex", "pcmu", "audio_codec_blocked"),
        # The switch refuses the model the agent detected, after the key was taken.
        (403, '{"ok":false,"error":"audio_codec_apply_failed","detail":"c100x_test_build_codec_apply_blocked"}',
         "speex", "pcmu", "audio_codec_blocked"),
        (403, '{"ok":false,"error":"audio_codec_restore_failed",'
              '"detail":"c100x_codec_recovery_requires_stock_speex_backup"}',
         "pcmu", "speex", "audio_codec_blocked"),
        (403, '{"ok":false,"error":"maintenance_unauthorized"}', "speex", "pcmu", "invalid_maintenance_auth"),
        # The switch failed on the station; it did not restart.
        (500, '{"ok":false,"error":"audio_codec_apply_failed","detail":"write_failed"}',
         "speex", "pcmu", "audio_codec_write_failed"),
        (500, '{"ok":false,"error":"audio_codec_restore_failed","detail":"target_state_mismatch"}',
         "pcmu", "speex", "audio_codec_write_failed"),
        # Any other agent error keeps the general text.
        (500, '{"ok":false,"error":"out_of_memory"}', "speex", "pcmu", "audio_codec_failed"),
    ],
    ids=["busy", "model-check", "apply-blocked", "restore-blocked", "maintenance-key", "apply-write-failed",
         "restore-write-failed", "other-agent-error"],
)
def test_a_refused_write_names_why(status, body, running, chosen, error) -> None:
    action = "apply" if chosen == "pcmu" else "restore"
    api = _CodecApi(running=running, fail_write=_agent_answer(status, body, action))
    form = _step(_entry(api=api), {"audio_codec": chosen})
    assert form["errors"] == {"base": error}
    assert form["data_schema"]({}) == {"audio_codec": chosen}
    assert api.writes == [(action, True)]


def test_an_unreachable_agent_on_write_asks_to_check_the_connection() -> None:
    api = _CodecApi(fail_write=C300XAgentApiConnectionError("Cannot connect to host agent.local:8091"))
    form = _step(_entry(api=api), {"audio_codec": "pcmu"})
    assert form["errors"] == {"base": "audio_codec_failed"}


def test_a_write_without_a_restart_says_the_codec_waits_for_the_next_one() -> None:
    api = _CodecApi(reboots=False)
    entry = _entry(api=api)
    form = _step(entry, {"audio_codec": "pcmu"})
    assert form["errors"] == {"base": "audio_codec_restart_pending"}
    # Sent again: the files hold it already, so nothing is written twice, and
    # the station still runs Speex, so it is no success either.
    again = _step(entry, {"audio_codec": "pcmu"})
    assert again["errors"] == {"base": "audio_codec_restart_pending"}
    assert again["data_schema"]({}) == {"audio_codec": "pcmu"}
    assert api.writes == [("apply", True)]
    # Back to the codec that runs: the files are written back.
    result = _step(entry, {"audio_codec": "speex"})
    assert (result["type"], result["step_id"]) == ("menu", "video_audio")
    assert api.writes == [("apply", True), ("restore", True)]


def test_a_codec_saved_but_not_running_yet_is_no_success() -> None:
    api = _CodecApi(running="speex", configured="pcmu")
    form = _step(_entry(api=api), {"audio_codec": "pcmu"})
    assert form["errors"] == {"base": "audio_codec_restart_pending"}
    assert api.writes == []


def test_an_unreachable_station_explains_and_goes_back_to_the_menu() -> None:
    entry = _entry(api=_CodecApi(fail_read=True))
    form = _step(entry)
    assert form["errors"] == {"base": "cannot_connect"}
    assert form["data_schema"]({}) == {}
    result = _step(entry, {})
    assert (result["type"], result["step_id"]) == ("menu", "video_audio")


def test_a_station_without_the_codec_files_explains() -> None:
    api = _CodecApi()

    async def unsupported() -> dict[str, Any]:
        return {"ok": True, "supported": False, "state": "partial"}

    api.async_audio_codec_status = unsupported  # type: ignore[method-assign]
    form = _step(_entry(api=api), {"audio_codec": "pcmu"})
    assert form["errors"] == {"base": "audio_codec_unsupported"}
    assert api.writes == []


@pytest.mark.parametrize("name", ["strings.json", "translations/de.json", "translations/en.json",
                                  "translations/es.json", "translations/fr.json", "translations/it.json"])
def test_every_language_has_the_setting_and_no_select(name) -> None:
    texts = json.loads((TEXTS / name).read_text(encoding="utf-8"))
    options = texts["options"]
    assert options["step"]["video_audio"]["menu_options"]["audio_codec"]
    assert options["step"]["video_audio"]["menu_option_descriptions"]["audio_codec"]
    step = options["step"]["audio_codec"]
    assert step["title"] and "{running}" in step["description"]
    assert step["data"]["audio_codec"] and step["data_description"]["audio_codec"]
    for key in ("audio_codec_failed", "audio_codec_busy", "audio_codec_blocked", "audio_codec_write_failed",
                "audio_codec_unsupported", "audio_codec_restart_pending"):
        assert options["error"][key]
    assert set(texts["selector"]["audio_codec"]["options"]) == {"speex", "pcmu"}
    assert "audio_codec" not in texts["entity"]["select"]
