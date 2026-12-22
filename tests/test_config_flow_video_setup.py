"""New installations offer verified camera recommendations before snapshots."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import aiohttp_client

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.config_flow import BticinoC300XConfigFlow


def wizard(monkeypatch, *, dual=True, model="C300X"):
    flow = BticinoC300XConfigFlow()
    flow.hass = object()
    flow._setup_connection = {"agent_host": "agent.local", "agent_token": "token",
                              "maintenance_token": "maintenance"}
    flow._setup_agent_info = {"model": model, "model_check": "ok", "capabilities": {
        "maintenance": {"supported": True, "camera_quality": True, "camera_quality_low": dual},
    }}
    flow.async_step_user_visitor_snapshot = AsyncMock(return_value={"step_id": "user_visitor_snapshot"})
    flow.async_step_user_device_activations = AsyncMock(return_value={"step_id": "user_device_activations"})
    flow._async_validate_setup_identity = AsyncMock(return_value={})
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: object())
    return flow


def quality(stream, size, sizes, bitrate=180, fps=10):
    return {"ok": True, "supported": True, "stream": stream, "size": size, "sizes": sizes,
            "bitrate_kbps": bitrate, "fps": fps,
            "bitrate_min": 100, "bitrate_max": 2000, "fps_min": 5, "fps_max": 30}


def test_setup_routes_through_both_video_profiles_without_implicit_writes(monkeypatch):
    flow = wizard(monkeypatch)
    calls = []

    async def station(self, *, low=False, **kwargs):
        calls.append((low, kwargs))
        if low:
            return quality("low", "400x288", ["400x288", "640x384"])
        return quality("high", "688x480", ["688x480", "960x576"], 800, 15)

    monkeypatch.setattr(C300XAgentApi, "async_camera_quality", station)

    async def exercise():
        features = await flow.async_step_user_features()
        defaults = features["data_schema"]({})
        assert defaults["video_enabled"] is True
        form = await flow.async_step_user_features(defaults)
        assert form["step_id"] == "user_video_quality"
        assert form["description_placeholders"] == {
            "model": "C300X",
            "high_factory": "688×480 · 43:30 · 800 kbit/s · 15 fps",
            "low_factory": "400×288 · 25:18 · 180 kbit/s · 10 fps",
            "high_saved": "688×480 · 43:30 · 800 kbit/s · 15 fps",
            "high_recommended": "960×576 · 5:3 · 800 kbit/s · 25 fps",
            "low_saved": "400×288 · 25:18 · 180 kbit/s · 10 fps",
            "low_recommended": "640×384 · 5:3 · 180 kbit/s · 10 fps",
        }
        choices = form["data_schema"]({})
        assert choices == {"use_recommended_high": True, "use_recommended_low": True}
        assert await flow.async_step_user_video_quality(dict.fromkeys(choices, False)) == {
            "step_id": "user_visitor_snapshot",
        }

    asyncio.run(exercise())
    assert calls == [(False, {}), (True, {})]


@pytest.mark.parametrize("changed", [False, True])
def test_confirming_factory_recommendation_rechecks_the_saved_profile(monkeypatch, changed):
    flow = wizard(monkeypatch, dual=False)
    factory = quality("high", "688x480", ["688x480", "960x576"], 800, 15)
    latest = {**factory, "fps": 24} if changed else factory
    api = AsyncMock(side_effect=[factory, latest, {"ok": True}])
    monkeypatch.setattr(C300XAgentApi, "async_camera_quality", api)

    async def exercise():
        form = await flow.async_step_user_features({"video_enabled": True})
        assert api.await_count == 1
        return await flow.async_step_user_video_quality(form["data_schema"]({}))

    result = asyncio.run(exercise())
    if changed:
        assert api.await_count == 2
        assert result["errors"] == {"base": "setup_video_quality_changed"}
        assert result["data_schema"]({}) == {"use_recommended_high": False}
    else:
        api.assert_awaited_with(low=False, size="960x576", bitrate_kbps=800, fps=25, reboot=False)


@pytest.mark.parametrize("wrong_station", [False, True])
def test_hq_choice_is_checked_and_saved_without_reboot_on_the_single_low_path(monkeypatch, wrong_station):
    flow = wizard(monkeypatch, dual=False, model="C100X")
    calls = []

    async def station(self, *, low=False, **kwargs):
        calls.append((low, kwargs))
        return quality("low", "640x480", ["640x480"], 500, 10)

    monkeypatch.setattr(C300XAgentApi, "async_camera_quality", station)
    if wrong_station:
        flow._async_validate_setup_identity.return_value = {"base": "wrong_device"}

    async def exercise():
        form = await flow.async_step_user_features({"video_enabled": True})
        assert form["data_schema"]({}) == {"use_recommended_low": False}
        assert form["description_placeholders"]["low_factory"] == "640×480 · 4:3 · 800 kbit/s · 12 fps"
        assert form["description_placeholders"]["high_factory"] == "-"
        assert form["description_placeholders"]["low_recommended"] == "640×480 · 4:3 · 800 kbit/s · 12 fps"
        return await flow.async_step_user_video_quality({"use_recommended_low": True})

    done = asyncio.run(exercise())
    assert calls[:2] == [(False, {}), (False, {})]
    if wrong_station:
        assert done["errors"] == {"base": "wrong_device"}
        assert len(calls) == 2
    else:
        assert done["step_id"] == "user_visitor_snapshot"
        assert calls[2:] == [(False, {"size": "640x480", "bitrate_kbps": 800, "fps": 12, "reboot": False})]


def test_quality_and_snapshot_steps_are_skipped_when_video_is_disabled(monkeypatch):
    flow = wizard(monkeypatch)
    api = AsyncMock()
    monkeypatch.setattr(C300XAgentApi, "async_camera_quality", api)
    result = asyncio.run(flow.async_step_user_features({"video_enabled": False}))
    assert result["step_id"] == "user_device_activations"
    api.assert_not_awaited()


@pytest.mark.parametrize(("secondary", "size"), [(False, "400x288"), (True, "640x384")])
def test_setup_saves_the_same_c300x_low_quality_as_options(monkeypatch, secondary, size):
    flow = wizard(monkeypatch, dual=secondary)
    calls = []

    async def station(self, *, low=False, **kwargs):
        if kwargs:
            calls.append((low, kwargs))
        if secondary and not low:
            return quality("high", "960x576", ["960x576"], 800, 15)
        return quality("low", "400x288", ["400x288", "640x384"], 1100, 24)

    monkeypatch.setattr(C300XAgentApi, "async_camera_quality", station)

    async def exercise():
        form = await flow.async_step_user_features({"video_enabled": True})
        assert "180 kbit/s · 10 fps" in form["description_placeholders"]["low_recommended"]
        return await flow.async_step_user_video_quality({"use_recommended_low": True})

    assert asyncio.run(exercise())["step_id"] == "user_visitor_snapshot"
    assert calls == [(secondary, {"size": size, "bitrate_kbps": 180, "fps": 10, "reboot": False})]
