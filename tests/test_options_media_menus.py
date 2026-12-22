"""General, Video, Audio and Visitor images are areas of their own in the settings."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x.camera_media.ha_compat import (
    HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO,
)
from custom_components.bticino_c300x.config_flow_features import current_feature_options
from custom_components.bticino_c300x.config_schemas import setup_features_schema
from custom_components.bticino_c300x.const import (
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_HUM_FILTER,
    CONF_HUM_PROFILE,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_VIDEO_ENABLED,
    CONF_WEBRTC_ICE_POLICY,
)
from tests.test_audio_codec_options import FW_1_7_19, FW_3_0_6, _entry
from tests.test_config_flow_helpers import _options_flow

SAVED = {
    CONF_CREATE_HOMEASSISTANT_USER: False,
    CONF_WEBRTC_ICE_POLICY: "prefer_ipv4_ula",
    CONF_DOOR_AUDIO_LEVEL_DB: 3,
    CONF_AUDIO_FINE_GAIN_DB: 1,
    CONF_NATIVE_TWO_WAY_AUDIO: False,
}


def _station(info: dict[str, Any] = FW_1_7_19, *, video: bool = True) -> Any:
    entry = _entry(info)
    entry.data.update({**SAVED, CONF_VIDEO_ENABLED: video})
    # The forms name the Display patch state in their texts.
    entry.runtime_data.api.async_qml_patch_status = AsyncMock(return_value={})
    return entry


def _flow(entry: Any) -> Any:
    flow = _options_flow(entry)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return flow


def _menu(entry: Any, step: str) -> dict[str, Any]:
    return asyncio.run(getattr(_flow(entry), f"async_step_{step}")())


def _effective(entry: Any, key: str) -> Any:
    return entry.options.get(key, entry.data.get(key))


@pytest.mark.parametrize(("info", "video", "areas"), [
    (FW_1_7_19, True, ["features", "video", "audio"]),
    # Without video the station's codec is still there to choose.
    (FW_1_7_19, False, ["features", "audio"]),
    (FW_3_0_6, False, ["features"]),
], ids=["video", "codec-only", "nothing-media"])
def test_the_settings_menu_lists_general_video_audio_and_visitor_images_in_order(info, video, areas) -> None:
    menu = _menu(_station(info, video=video), "init")["menu_options"]
    assert menu[1:1 + len(areas)] == areas
    assert menu[0] in {"display", "dashboard_alarm"}
    assert menu[-3:] == ["devices", "speech_ai", "done"]


def test_the_video_and_audio_menus_show_what_the_station_has() -> None:
    assert _menu(_station(), "audio")["menu_options"] == ["audio_levels", "audio_codec", "init"]
    assert _menu(_station(video=False), "audio")["menu_options"] == ["audio_codec", "init"]
    assert _menu(_station(FW_3_0_6), "audio")["menu_options"] == ["audio_levels", "init"]
    assert _menu(_station(), "video")["menu_options"][-3:] == ["visitor_snapshot", "live_connection", "init"]
    # Reached without video (an old link): the settings menu, not an empty submenu.
    for entry, step in ((_station(video=False), "video"), (_station(FW_3_0_6, video=False), "audio")):
        assert _menu(entry, step)["step_id"] == "init"


def test_the_levels_form_saves_only_its_fields_and_returns_to_the_audio_menu() -> None:
    entry = _station()
    flow = _flow(entry)
    asyncio.run(flow.async_step_audio())
    form = asyncio.run(flow.async_step_audio_levels())
    assert form["step_id"] == "audio_levels"
    assert {str(key) for key in form["data_schema"].schema} <= {
        CONF_DOOR_AUDIO_LEVEL_DB, CONF_AUDIO_FINE_GAIN_DB, CONF_NATIVE_TWO_WAY_AUDIO,
    }
    result = asyncio.run(flow.async_step_audio_levels({
        CONF_DOOR_AUDIO_LEVEL_DB: "9", CONF_AUDIO_FINE_GAIN_DB: -2, CONF_NATIVE_TWO_WAY_AUDIO: True,
    }))
    assert (result["type"], result["step_id"]) == ("menu", "audio")
    assert (_effective(entry, CONF_DOOR_AUDIO_LEVEL_DB), _effective(entry, CONF_AUDIO_FINE_GAIN_DB)) == (9, -2)
    assert _effective(entry, CONF_NATIVE_TWO_WAY_AUDIO) is HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
    # What the other forms show stays as saved.
    assert _effective(entry, CONF_VIDEO_ENABLED) is True
    assert _effective(entry, CONF_CREATE_HOMEASSISTANT_USER) is False
    assert _effective(entry, CONF_WEBRTC_ICE_POLICY) == "prefer_ipv4_ula"


def _hum_station(supported: object, *, saved: str = "mild", notch: object = True) -> Any:
    entry = _station()
    entry.data[CONF_HUM_FILTER] = saved
    level = {"door_level_db": 3, "fine_gain_db": 1, "hum_filter": saved, "hum_filter_supported": supported,
             "hum_notch": None, "hum_notch_supported": notch}
    entry.runtime_data.api.async_doorbell_video_status = AsyncMock(
        return_value={"bridge": {"audio_level": level}},
    )
    return entry


def _levels_form(entry: Any) -> tuple[Any, dict[str, Any]]:
    flow = _flow(entry)
    asyncio.run(flow.async_step_audio())
    return flow, asyncio.run(flow.async_step_audio_levels())


def test_the_levels_form_offers_the_hum_filter_where_the_agent_reports_it() -> None:
    entry = _hum_station(True)
    flow, form = _levels_form(entry)

    keys = [str(key) for key in form["data_schema"].schema]
    assert keys.index(CONF_HUM_FILTER) == keys.index(CONF_AUDIO_FINE_GAIN_DB) + 1
    field = next(key for key in form["data_schema"].schema if str(key) == CONF_HUM_FILTER)
    assert field.default() == "mild"
    selector = form["data_schema"].schema[field]
    assert selector.config["translation_key"] == "hum_filter"
    assert selector.config["mode"] == "dropdown"
    assert selector.config["options"] == ["off", "mild", "strong", "learned"]

    # The same save with the saved filter and with another one: only the filter differs.
    form_input = {CONF_DOOR_AUDIO_LEVEL_DB: "6", CONF_AUDIO_FINE_GAIN_DB: 1, CONF_NATIVE_TWO_WAY_AUDIO: False}
    same = _hum_station(True)
    asyncio.run(_levels_form(same)[0].async_step_audio_levels({**form_input, CONF_HUM_FILTER: "mild"}))
    result = asyncio.run(flow.async_step_audio_levels({**form_input, CONF_HUM_FILTER: "strong"}))
    assert (result["type"], result["step_id"]) == ("menu", "audio")
    before, after = current_feature_options(same), current_feature_options(entry)
    assert {key for key in after if after[key] != before.get(key)} == {CONF_HUM_FILTER}
    assert (before[CONF_HUM_FILTER], after[CONF_HUM_FILTER]) == ("mild", "strong")


def test_the_levels_form_offers_off_and_learned_where_the_agent_has_only_the_notches() -> None:
    entry = _hum_station(False, saved="learned")
    flow, form = _levels_form(entry)

    field = next(key for key in form["data_schema"].schema if str(key) == CONF_HUM_FILTER)
    assert field.default() == "learned"
    assert form["data_schema"].schema[field].config["options"] == ["off", "learned"]
    asyncio.run(flow.async_step_audio_levels({
        CONF_DOOR_AUDIO_LEVEL_DB: "6", CONF_AUDIO_FINE_GAIN_DB: 1, CONF_NATIVE_TWO_WAY_AUDIO: False,
        CONF_HUM_FILTER: "off",
    }))
    assert _effective(entry, CONF_HUM_FILTER) == "off"


def test_saving_the_levels_keeps_the_learned_profile() -> None:
    entry = _hum_station(True, saved="learned")
    profile = {"step_mhz": 50000, "top_hz": 1450, "lines": 18, "strongest_db": -31.5, "reduction_db": 14.2,
               "learned_at": "2026-12-19T10:00:00+00:00"}
    entry.options = {**entry.options, CONF_HUM_PROFILE: profile}
    flow, form = _levels_form(entry)

    assert CONF_HUM_PROFILE not in {str(key) for key in form["data_schema"].schema}
    asyncio.run(flow.async_step_audio_levels({
        CONF_DOOR_AUDIO_LEVEL_DB: "9", CONF_AUDIO_FINE_GAIN_DB: 1, CONF_NATIVE_TWO_WAY_AUDIO: False,
        CONF_HUM_FILTER: "learned",
    }))
    assert _effective(entry, CONF_DOOR_AUDIO_LEVEL_DB) == 9
    assert entry.options[CONF_HUM_PROFILE] == profile


@pytest.mark.parametrize(("supported", "notch"), [(False, False), (None, None)], ids=["neither", "not-reported"])
def test_the_levels_form_hides_the_hum_filter_and_keeps_the_saved_one(supported, notch) -> None:
    entry = _hum_station(supported, saved="strong", notch=notch)
    flow, form = _levels_form(entry)

    assert CONF_HUM_FILTER not in {str(key) for key in form["data_schema"].schema}
    asyncio.run(flow.async_step_audio_levels({
        CONF_DOOR_AUDIO_LEVEL_DB: "6", CONF_AUDIO_FINE_GAIN_DB: 1, CONF_NATIVE_TWO_WAY_AUDIO: False,
    }))
    assert _effective(entry, CONF_DOOR_AUDIO_LEVEL_DB) == 6
    assert _effective(entry, CONF_HUM_FILTER) == "strong"


def test_the_setup_wizard_and_the_general_form_never_show_the_hum_filter() -> None:
    assert CONF_HUM_FILTER not in {str(key) for key in setup_features_schema(True).schema}
    entry = _hum_station(True)
    flow = _flow(entry)
    form = asyncio.run(flow.async_step_features())
    assert CONF_HUM_FILTER not in {str(key) for key in form["data_schema"].schema}


def test_the_connection_form_saves_only_the_connection_paths_and_returns_to_the_video_menu() -> None:
    entry = _station()
    entry.data[CONF_WEBRTC_ICE_POLICY] = "all"
    flow = _flow(entry)
    asyncio.run(flow.async_step_video())
    form = asyncio.run(flow.async_step_live_connection())
    assert [str(key) for key in form["data_schema"].schema] == [CONF_WEBRTC_ICE_POLICY]
    result = asyncio.run(flow.async_step_live_connection({CONF_WEBRTC_ICE_POLICY: "prefer_ipv4_ula"}))
    assert (result["type"], result["step_id"]) == ("menu", "video")
    assert _effective(entry, CONF_WEBRTC_ICE_POLICY) == "prefer_ipv4_ula"
    for key in (CONF_VIDEO_ENABLED, CONF_CREATE_HOMEASSISTANT_USER, CONF_DOOR_AUDIO_LEVEL_DB,
                CONF_AUDIO_FINE_GAIN_DB, CONF_NATIVE_TWO_WAY_AUDIO):
        assert _effective(entry, key) == {**SAVED, CONF_VIDEO_ENABLED: True}[key], key


def test_the_general_form_shows_only_video_and_its_access() -> None:
    form = asyncio.run(_flow(_station()).async_step_features())
    keys = [str(key) for key in form["data_schema"].schema]
    assert keys[0] == CONF_VIDEO_ENABLED and CONF_CREATE_HOMEASSISTANT_USER not in keys
    assert not {CONF_WEBRTC_ICE_POLICY, CONF_DOOR_AUDIO_LEVEL_DB, CONF_AUDIO_FINE_GAIN_DB,
                CONF_NATIVE_TWO_WAY_AUDIO} & set(keys)
