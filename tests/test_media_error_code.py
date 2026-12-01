"""Remote support sees the step a station video start failed at.

The agent stores that step as a fixed code (``media_takeover_failed``,
``ondemand_sip_setup_failed:answer_486``, ...). Diagnostics used to reduce it
to a boolean and no entity showed it, so a report could not tell which step
failed. Only a strict code is passed on: anything else may be text that
cannot be redacted.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x.camera import C300XDoorbellCamera
from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED
from custom_components.bticino_c300x.diagnostics import _async_video_bridge_diagnostics
from tests.test_camera import _FakeEntry as _CameraEntry
from tests.test_diagnostics import _FakeEntry as _DiagnosticsEntry

_AT = "2026-11-30T18:04:12Z"


def _bridge_diagnostics(bridge: dict[str, Any]) -> dict[str, Any]:
    class _Api:
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {"bridge": bridge}

    entry = _DiagnosticsEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=SimpleNamespace(api=_Api()),
    )
    section = asyncio.run(
        _async_video_bridge_diagnostics(entry, entry.runtime_data)  # type: ignore[arg-type]
    )
    assert section is not None
    return section


@pytest.mark.parametrize(
    "code",
    [
        "media_takeover_failed",
        "rtp_socket_failed",
        "ondemand_sip_setup_failed:answer_486",
        "ondemand_sip_setup_failed:register_io",
        "home_call_talkback_start_failed",
    ],
)
def test_diagnostics_show_the_agent_error_code_and_its_time(code: str) -> None:
    section = _bridge_diagnostics({"last_error": code, "last_error_at": _AT})

    assert section["last_error"] == code
    assert section["last_error_at"] == _AT
    assert "last_error_present" not in section


@pytest.mark.parametrize(
    "value",
    [
        "connect /dev/video0 failed",
        "ondemand_sip_setup_failed:sip:ha@192.0.2.20",
        "answer_401 realm=station",
        "Media_Takeover_Failed",
        "a:b:c",
        "code\n",
        ":answer_486",
        "x" * 41,
        "ondemand_sip_setup_failed:" + "y" * 32,
        "",
        17,
        None,
    ],
)
def test_diagnostics_drop_a_value_that_is_not_a_fixed_code(value: Any) -> None:
    section = _bridge_diagnostics({"last_error": value, "last_error_at": _AT})

    assert section["last_error"] is None
    # A time without its code tells nothing.
    assert section["last_error_at"] is None
    if isinstance(value, str) and value:
        assert value.strip() not in json.dumps(section)


@pytest.mark.parametrize("at", ["yesterday", "2026-11-30 18:04:12", f"{_AT}\n", None])
def test_diagnostics_keep_the_code_but_drop_an_unexpected_time(at: Any) -> None:
    section = _bridge_diagnostics({"last_error": "talkback_start_failed", "last_error_at": at})

    assert section["last_error"] == "talkback_start_failed"
    assert section["last_error_at"] is None


def test_station_camera_shows_the_error_code_without_recording_it() -> None:
    camera = C300XDoorbellCamera(_CameraEntry())  # type: ignore[arg-type]

    camera._apply_status(
        {"bridge": {"last_error": "ondemand_sip_setup_failed:answer_timeout", "last_error_at": _AT}}
    )
    attrs = camera.extra_state_attributes
    assert attrs["last_media_error"] == "ondemand_sip_setup_failed:answer_timeout"
    assert attrs["last_media_error_at"] == _AT
    assert {"last_media_error", "last_media_error_at"} <= camera._unrecorded_attributes
    assert {"snapshot_latest", "snapshot_captured_at"} <= camera._unrecorded_attributes

    camera._apply_status({"bridge": {"last_error": "connect /dev/video0 failed"}})
    attrs = camera.extra_state_attributes
    assert attrs["last_media_error"] is None
    assert attrs["last_media_error_at"] is None

    # A started session clears the code on the agent; the attribute follows.
    camera._apply_status({"bridge": {"last_error": None, "last_error_at": None}})
    assert camera.extra_state_attributes["last_media_error"] is None


def test_closing_the_window_keeps_the_last_error_code() -> None:
    camera = C300XDoorbellCamera(_CameraEntry())  # type: ignore[arg-type]
    camera._apply_status({"bridge": {"last_error": "media_takeover_failed", "last_error_at": _AT}})

    camera._clear_video_window()

    assert camera.extra_state_attributes["last_media_error"] == "media_takeover_failed"
