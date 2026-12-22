"""The camera quality area of the settings: both values in one write, one restart."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x.api import C300XAgentApiError
from custom_components.bticino_c300x.camera_dimensions import camera_size_label
from custom_components.bticino_c300x.config_flow_camera_quality import _placeholders
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_VIDEO_ENABLED,
)
from tests.test_config_flow_helpers import _options_flow, _options_menu_of


class _QualityApi:
    def __init__(self, *, supported: bool = True, fail_read: bool = False, fail_write: bool = False) -> None:
        self.values: dict[str, Any] = {"bitrate_kbps": 800, "fps": 15, "size": "688x480"}
        self.supported = supported
        self.fail_read = fail_read
        self.fail_write = fail_write
        self.writes: list[dict[str, Any]] = []

    async def async_camera_quality(self, **changes: Any) -> dict[str, Any]:
        if changes:
            assert changes.pop("reboot") is False
            self.writes.append(changes)
            if self.fail_write:
                raise C300XAgentApiError("refused")
            self.values.update(changes)
        elif self.fail_read:
            raise C300XAgentApiError("offline")
        return {"ok": True, "supported": self.supported, **self.values,
                "running_bitrate_kbps": 800, "running_fps": 15, "running_size": "688x480",
                "bitrate_min": 300, "bitrate_max": 3000, "fps_min": 5, "fps_max": 30,
                "sizes": ["688x480", "704x576"]}


def _entry(api: _QualityApi | None, *, offered: bool = True, video: bool = True) -> SimpleNamespace:
    maintenance = {"supported": True, "camera_quality": offered}
    return SimpleNamespace(
        entry_id="entry-1",
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token",
              CONF_VIDEO_ENABLED: video},
        options={},
        runtime_data=SimpleNamespace(capabilities={"maintenance": maintenance}, api=api),
    )


def _open(entry: SimpleNamespace, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
    flow = _options_flow(entry)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    result = asyncio.run(flow.async_step_camera_quality(user_input))
    return asyncio.run(flow._finish_media()) or result

def _media_menu(entry: SimpleNamespace) -> list[str]:
    flow = _options_flow(entry)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]
    return asyncio.run(flow.async_step_video())["menu_options"]


def test_the_area_is_offered_only_with_video_where_the_agent_offers_it() -> None:
    root = _options_menu_of(_entry(_QualityApi()))
    assert "video" in root and "visitor_snapshot" not in root
    assert not {"camera_quality", "camera_quality_low"}.intersection(root)
    menu = _media_menu(_entry(_QualityApi()))
    assert menu.index("picture_quality") < menu.index("live_connection")
    assert "picture_quality" not in _media_menu(_entry(_QualityApi(), offered=False))
    assert "video" not in _options_menu_of(_entry(_QualityApi(), video=False))
    assert _media_menu(_entry(_QualityApi(), video=False))[0] == "display"


def test_dual_stream_options_offer_and_save_low_separately() -> None:
    requests: list[dict[str, Any]] = []
    api = _QualityApi()
    entry = _entry(api)
    assert "camera_quality_low" not in _media_menu(entry)
    entry.runtime_data.capabilities["maintenance"]["camera_quality_low"] = True
    menu = _media_menu(entry)
    assert menu == ["picture_quality", "visitor_snapshot", "live_connection", "init"]
    flow = _options_flow(entry)
    flow.async_show_menu = lambda **kwargs: {"type": "menu", **kwargs}  # type: ignore[method-assign]

    async def low_status(**kwargs: Any) -> dict[str, Any]:
        requests.append(kwargs)
        return {"supported": True, "stream": "low", "size": "400x288", "sizes": ["400x288", "640x384"],
                "bitrate_kbps": 180, "bitrate_min": 100, "bitrate_max": 2000, "fps": 10}

    api.async_camera_quality = low_status  # type: ignore[method-assign]
    asyncio.run(flow.async_step_video())
    assert asyncio.run(flow.async_step_picture_quality())["menu_options"] == ["camera_quality_high", "camera_quality_low", "video"]
    form = asyncio.run(flow.async_step_camera_quality_low())
    assert form["step_id"] == "camera_quality_low"
    assert form["data_schema"]({}) == {"size": "400x288", "bitrate_kbps": 180, "fps": 10}
    result = asyncio.run(flow.async_step_camera_quality_low({"size": "640x384", "bitrate_kbps": 500, "fps": 12}))
    assert (result["type"], result["step_id"]) == ("menu", "picture_quality")
    assert requests == [{"low": True}, {"low": True}]
    assert asyncio.run(flow._finish_media()) is None
    assert requests[2:] == [{"low": True}, {"low": True, "reboot": False, "size": "640x384", "bitrate_kbps": 500, "fps": 12}]


def test_the_settings_menu_opens_before_the_entry_has_runtime_data() -> None:
    entry = _entry(None)
    del entry.runtime_data
    menu = _options_menu_of(entry)
    assert menu[0] == "display_mode"
    assert "camera_quality" not in menu


def test_the_form_starts_from_the_values_on_the_device() -> None:
    form = _open(_entry(_QualityApi()))
    assert form["step_id"] == "camera_quality" and form["errors"] == {}
    assert form["data_schema"]({}) == {"size": "688x480", "bitrate_kbps": 800, "fps": 15}
    assert form["description_placeholders"] == {
        "running": "688×480 · 43:30, 800 kbit/s, 15 fps",
        "recommended": "688×480 · 43:30 · 800 kbit/s · 25 fps",
        "factory": "688×480 · 43:30 · 800 kbit/s · 15 fps",
    }


@pytest.mark.parametrize(
    ("model", "stream", "secondary", "size", "factory", "recommended"),
    [
        ("C300X", "high", False, "960x576", "688×480 · 43:30 · 800 kbit/s · 15 fps", "960×576 · 5:3 · 800 kbit/s · 25 fps"),
        ("C300X", "low", True, "640x384", "400×288 · 25:18 · 180 kbit/s · 10 fps", "640×384 · 5:3 · 180 kbit/s · 10 fps"),
        ("C300X", "low", False, "640x384", "400×288 · 25:18 · 180 kbit/s · 10 fps", "400×288 · 25:18 · 180 kbit/s · 10 fps"),
        ("C100X", "low", False, "720x432", "640×480 · 4:3 · 800 kbit/s · 12 fps", "640×480 · 4:3 · 800 kbit/s · 12 fps"),
    ],
)
def test_factory_and_recommended_values_do_not_use_current_settings(
    model, stream, secondary, size, factory, recommended, monkeypatch,
) -> None:
    monkeypatch.setattr("custom_components.bticino_c300x.config_flow_camera_quality.entry_model", lambda entry: model)
    status = {
        "supported": True, "stream": stream, "sizes": [size],
        "running_size": size, "running_bitrate_kbps": 1500, "running_fps": 24,
    }
    assert _placeholders(status, _entry(None), secondary=secondary) == {
        "running": f"{camera_size_label(size)}, 1500 kbit/s, 24 fps", "recommended": recommended, "factory": factory,
    }


def test_size_selector_labels_the_coded_ratio_without_changing_submitted_values() -> None:
    form = _open(_entry(_QualityApi()))
    selector = next(value for key, value in form["data_schema"].schema.items() if str(key) == "size")
    assert selector.config["options"] == [
        {"value": "688x480", "label": "688×480 · 43:30"},
        {"value": "704x576", "label": "704×576 · 11:9"},
    ]
    assert selector("704x576") == "704x576"


def test_both_changed_values_are_saved_in_one_write() -> None:
    api = _QualityApi()
    result = _open(_entry(api), {"size": "704x576", "bitrate_kbps": 3000.0, "fps": 24.0})
    # One write: the device restarts once for all values.
    assert api.writes == [{"bitrate_kbps": 3000, "fps": 24, "size": "704x576"}]
    assert (result["type"], result["step_id"]) == ("menu", "init")


@pytest.mark.parametrize("fps", [25, 30])
def test_high_form_accepts_recommendation_and_upper_limit(fps: int) -> None:
    api = _QualityApi()
    form = _open(_entry(api))
    values = form["data_schema"]({"fps": fps})
    assert _open(_entry(api), values)["type"] == "menu"
    assert api.writes == [{"fps": fps}]


@pytest.mark.parametrize("stream,limit,bitrate", [("low", 25, 2000), ("high", 30, 3000)])
def test_missing_limits_use_the_selected_stream(stream: str, limit: int, bitrate: int) -> None:
    api = _QualityApi()
    read = api.async_camera_quality

    async def no_limits(**changes: Any) -> dict[str, Any]:
        status = await read(**changes)
        status.pop("fps_max")
        status.pop("bitrate_max")
        status.pop("bitrate_min")
        status["stream"] = stream
        return status

    api.async_camera_quality = no_limits  # type: ignore[method-assign]
    entry = _entry(api)
    schema = _open(entry)["data_schema"]
    values = schema({"fps": limit, "bitrate_kbps": bitrate})
    assert schema({"bitrate_kbps": 100 if stream == "low" else 300})
    assert _open(entry, {**values, "bitrate_kbps": bitrate + 10})["errors"] == {
        "bitrate_kbps": "camera_quality_out_of_range"
    }
    assert _open(entry, {**values, "fps": limit + 1})["errors"] == {"fps": "camera_quality_out_of_range"}
    assert api.writes == []
    assert _open(entry, values)["type"] == "menu"
    assert api.writes == [{"fps": limit, "bitrate_kbps": bitrate}]


@pytest.mark.parametrize(("field", "value"), [("fps", 25.5), ("fps", 15.5), ("bitrate_kbps", 801.5)])
def test_fractional_settings_never_save_a_truncated_value_or_other_changes(field: str, value: float) -> None:
    api = _QualityApi()
    entry = _entry(api)
    values = _open(entry)["data_schema"]({"size": "704x576", field: value})
    result = _open(entry, values)
    assert api.writes == []
    assert result["errors"] == {field: "camera_quality_out_of_range"}
    assert result["data_schema"]({})[field] == value


def test_only_a_changed_value_is_sent_and_no_change_writes_nothing() -> None:
    api = _QualityApi()
    _open(_entry(api), {"size": "688x480", "bitrate_kbps": 800.0, "fps": 20.0})
    assert api.writes == [{"fps": 20}]
    result = _open(_entry(api), {"size": "688x480", "bitrate_kbps": 800.0, "fps": 20.0})
    assert api.writes == [{"fps": 20}]
    assert (result["type"], result["step_id"]) == ("menu", "init")


def test_recommended_snapshot_both_directions() -> None:
    from unittest.mock import AsyncMock

    for before, after in (("688x480", "960x576"), ("960x576", "688x480")):
        api = _QualityApi()
        api.values["size"] = before
        flow = _options_flow(_entry(api))
        flow._load_saved = lambda: {}
        flow._feature_options = {"snapshot_width": 720, "snapshot_delay_seconds": 7}
        flow._async_save_options = AsyncMock(return_value={"type": "menu"})
        asyncio.run(flow.async_step_camera_quality({
            "size": after, "fps": 15, "bitrate_kbps": 800, "use_recommended_snapshot_size": True,
        }))
        assert not api.writes
        assert asyncio.run(flow._finish_media()) is None
        flow._async_save_options.assert_awaited_once()
        assert flow._feature_options == {"snapshot_width": 800, "snapshot_height": 480, "snapshot_delay_seconds": 7}
        assert api.writes == [{"size": after}]


def test_a_failed_write_keeps_the_form_with_what_was_typed() -> None:
    api = _QualityApi(fail_write=True)
    form = _open(_entry(api), {"size": "688x480", "bitrate_kbps": 3000.0, "fps": 15.0})
    assert form["step_id"] == "camera_quality"
    assert form["errors"] == {"base": "camera_quality_failed"}
    assert form["data_schema"]({})["bitrate_kbps"] == 3000


def test_an_unreachable_or_unsupported_device_explains_and_goes_back_to_the_menu() -> None:
    for entry, error in ((_entry(_QualityApi(fail_read=True)), "cannot_connect"),
                         (_entry(None), "cannot_connect"),
                         (_entry(_QualityApi(supported=False)), "camera_quality_unsupported")):
        form = _open(entry)
        assert form["errors"] == {"base": error}
        assert form["data_schema"]({}) == {}
        result = _open(entry, {})
        assert (result["type"], result["step_id"]) == ("menu", "init")


def test_firmware_3_offers_its_low_stream_and_keeps_a_size_not_offered() -> None:
    api = _QualityApi()
    api.values = {"bitrate_kbps": 180, "fps": 10, "size": "352x288"}
    real = api.async_camera_quality

    async def low(**changes: Any) -> dict[str, Any]:
        return {**await real(**changes), "stream": "low", "sizes": ["400x288"], "running_size": "352x288"}

    api.async_camera_quality = low  # type: ignore[method-assign]
    form = _open(_entry(api))
    sizes = form["data_schema"].schema["size"].config["options"]
    assert sizes == [
        {"value": "400x288", "label": "400×288 · 25:18"},
        {"value": "352x288", "label": "352×288 · 11:9"},
    ]
    assert "picture_quality" in _media_menu(_entry(api))
    assert form["description_placeholders"]["recommended"] == "400×288 · 25:18 · 180 kbit/s · 10 fps"


def test_high_dialog_recommends_display_ratio_only_when_the_agent_offers_it() -> None:
    api = _QualityApi()
    get = api.async_camera_quality

    async def high(**changes: Any) -> dict[str, Any]:
        return {**await get(**changes), "stream": "high", "sizes": ["688x480", "704x576", "960x576"]}

    api.async_camera_quality = high  # type: ignore[method-assign]
    form = asyncio.run(_options_flow(_entry(api)).async_step_camera_quality_high())
    assert form["step_id"] == "camera_quality_high"
    assert form["description_placeholders"]["recommended"] == "960×576 · 5:3 · 800 kbit/s · 25 fps"



def test_a_device_back_since_the_explanation_shows_the_values_instead() -> None:
    # The explanation had no fields; the device came back before it was sent.
    api = _QualityApi()
    form = _open(_entry(api), {})
    assert (form["step_id"], form["errors"]) == ("camera_quality", {})
    assert form["data_schema"]({}) == {"size": "688x480", "bitrate_kbps": 800, "fps": 15}
    assert api.writes == []


def test_a_value_in_the_file_outside_the_limits_can_stay_while_another_changes() -> None:
    # The agent keeps a saved value outside its limits; the form must let it through.
    api = _QualityApi()
    api.values = {"bitrate_kbps": 180, "fps": 40, "size": "688x480"}
    schema = _open(_entry(api))["data_schema"]
    assert schema({"size": "704x576"}) == {"size": "704x576", "bitrate_kbps": 180, "fps": 40}
    for wrong in ({"fps": 41}, {"fps": 4}, {"bitrate_kbps": 3050}, {"bitrate_kbps": 170}):
        try:
            schema(wrong)
        except Exception:  # noqa: BLE001 - any refusal of the selector
            continue
        raise AssertionError(f"{wrong} was taken")


def test_values_sent_while_the_device_is_away_are_not_dropped_silently() -> None:
    api = _QualityApi(fail_read=True)
    form = _open(_entry(api), {"size": "704x576", "bitrate_kbps": 3000.0, "fps": 24.0})
    assert (form["step_id"], form["errors"]) == ("camera_quality", {"base": "cannot_connect"})
    assert api.writes == []


def test_a_new_value_outside_the_limits_is_named_before_anything_is_sent() -> None:
    api = _QualityApi()
    api.values = {"bitrate_kbps": 180, "fps": 40, "size": "688x480"}
    form = _open(_entry(api), {"size": "688x480", "bitrate_kbps": 200.0, "fps": 31.0})
    assert form["errors"] == {"bitrate_kbps": "camera_quality_out_of_range", "fps": "camera_quality_out_of_range"}
    assert api.writes == []
    _open(_entry(api), {"size": "688x480", "bitrate_kbps": 180.0, "fps": 24.0})
    assert api.writes == [{"fps": 24}]


def test_two_profiles_and_codec_share_one_idle_restart_on_done() -> None:
    from unittest.mock import AsyncMock

    from tests.test_audio_codec_options import _CodecApi
    from tests.test_audio_codec_options import _entry as codec_entry

    api = _CodecApi()
    entry = codec_entry(api=api)
    entry.runtime_data.capabilities["maintenance"].update(camera_quality=True, camera_quality_low=True)
    stream = _QualityApi()

    async def quality(**values):
        low = values.pop("low", False)
        result = await stream.async_camera_quality(**values)
        return {**result, "stream": "low" if low else "high", "restart_required": bool(values)}

    api.async_camera_quality = quality
    api.async_reboot = AsyncMock()
    flow = _options_flow(entry)
    values = {"size": "688x480", "bitrate_kbps": 1500, "fps": 15}
    asyncio.run(flow.async_step_camera_quality_high(values))
    assert asyncio.run(flow.async_step_camera_quality_high())["data_schema"]({})["bitrate_kbps"] == 1500
    asyncio.run(flow.async_step_camera_quality_low({**values, "bitrate_kbps": 600}))
    asyncio.run(flow.async_step_audio_codec({"audio_codec": "pcmu"}))
    assert not stream.writes and not api.writes
    api.async_reboot.assert_not_called()
    assert asyncio.run(flow.async_step_done())["type"] == "create_entry"
    assert stream.writes == [{"bitrate_kbps": 1500}, {"bitrate_kbps": 600}]
    assert api.writes == [("apply", False)]
    api.async_reboot.assert_awaited_once_with(only_if_idle=True)
