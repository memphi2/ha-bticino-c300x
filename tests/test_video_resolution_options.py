"""Video resolution: High or Low for live views and doorbell calls, saved on the station."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x.api import C300XAgentApiError
from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED
from tests.test_api import _maintenance_api, _QueuedSession
from tests.test_config_flow_helpers import _options_flow
from tests.test_options_display_menu import _entry

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"


def _station(api: object, *, offered: bool = True, video: bool = True, ring: bool = True) -> SimpleNamespace:
    entry = _entry()
    entry.data[CONF_VIDEO_ENABLED] = video
    maintenance = {"supported": True, "camera_quality": True}
    if offered:
        maintenance["video_resolution_live"] = True
        maintenance["video_resolution_ring"] = ring
    entry.runtime_data = SimpleNamespace(api=api, capabilities={"maintenance": maintenance})
    return entry


def test_the_video_resolution_is_offered_only_with_video_and_a_field_to_set() -> None:
    async def exercise() -> None:
        menu = (await _options_flow(_station(None)).async_step_video())["menu_options"]
        assert menu[0] == "picture_quality"
        for entry, back in ((_station(None, offered=False), "video"), (_station(None, video=False), "init")):
            flow = _options_flow(entry)
            assert "video_resolution" not in (await flow.async_step_video())["menu_options"]
            # Reached anyway (an old link): back to the menu, nothing read.
            assert (await flow.async_step_video_resolution())["step_id"] == back
        # The former High video over SIP area is gone.
        assert not hasattr(_options_flow(_station(None)), "async_step_sip_video_high")

    asyncio.run(exercise())


def test_the_form_shows_the_stations_choice_and_saves_both_views() -> None:
    async def exercise() -> None:
        saved = {"ok": True, "live_high": True, "ring_high": False}
        api = SimpleNamespace(async_video_resolution=AsyncMock(side_effect=[
            saved, saved, saved, {"ok": True, "live_high": False, "ring_high": True},
        ]))
        entry = _station(api)
        flow = _options_flow(entry)
        form = await flow.async_step_video_resolution()
        assert form["step_id"] == "video_resolution"
        assert form["data_schema"]({}) == {"live_view": "high", "doorbell_calls": "low"}
        result = await flow.async_step_video_resolution({"live_view": "low", "doorbell_calls": "high"})
        assert result["step_id"] == "video"
        assert await flow._finish_media() is None
        api.async_video_resolution.assert_awaited_with(live_high=False, ring_high=True)
        # The station holds the values; the entry keeps none.
        assert not entry.options

    asyncio.run(exercise())


def test_an_unchanged_choice_writes_nothing() -> None:
    async def exercise() -> None:
        api = SimpleNamespace(async_video_resolution=AsyncMock(
            return_value={"ok": True, "live_high": True, "ring_high": True},
        ))
        result = await _options_flow(_station(api)).async_step_video_resolution(
            {"live_view": "high", "doorbell_calls": "high"},
        )
        assert result["step_id"] == "video"
        api.async_video_resolution.assert_awaited_once_with()

    asyncio.run(exercise())


@pytest.mark.parametrize("answer", [
    C300XAgentApiError("write failed"),
    {"ok": True, "live_high": True, "ring_high": True},
], ids=["refused", "not-taken"])
def test_a_failed_save_keeps_the_choice_on_the_form(answer) -> None:
    async def exercise() -> None:
        api = SimpleNamespace(async_video_resolution=AsyncMock(side_effect=[
            {"ok": True, "live_high": True, "ring_high": True}, {"ok": True, "live_high": True, "ring_high": True}, answer,
        ]))
        flow = _options_flow(_station(api))
        await flow.async_step_video_resolution(
            {"live_view": "low", "doorbell_calls": "high"},
        )
        result = await flow._finish_media()
        assert result["errors"] == {"base": "camera_quality_failed"}
        assert result["data_schema"]({}) == {"live_view": "low", "doorbell_calls": "high"}

    asyncio.run(exercise())


def test_an_unreachable_station_says_so_and_returns_to_the_menu() -> None:
    async def exercise() -> None:
        api = SimpleNamespace(async_video_resolution=AsyncMock(side_effect=C300XAgentApiError("offline")))
        flow = _options_flow(_station(api))
        form = await flow.async_step_video_resolution()
        assert form["errors"] == {"base": "cannot_connect"}
        assert form["data_schema"]({}) == {}
        assert (await flow.async_step_video_resolution({}))["step_id"] == "video"
        # A choice sent while the station is away stays on the form.
        kept = await flow.async_step_video_resolution({"live_view": "low", "doorbell_calls": "low"})
        assert kept["errors"] == {"base": "cannot_connect"}
        assert kept["data_schema"]({}) == {"live_view": "low", "doorbell_calls": "low"}

    asyncio.run(exercise())


def test_the_api_reads_and_saves_both_views_together() -> None:
    body = '{"ok": true, "live_high": false, "ring_high": true}'
    session = _QueuedSession([(200, body), (200, body)])
    api = _maintenance_api(session)
    assert asyncio.run(api.async_video_resolution()) == json.loads(body)
    assert asyncio.run(api.async_video_resolution(live_high=False, ring_high=True)) == json.loads(body)
    read, save = session.requests
    assert read["args"] == ("GET", "http://agent.local:8080/api/v1/maintenance/video-resolution")
    assert save["args"] == ("POST", "http://agent.local:8080/api/v1/maintenance/video-resolution")
    assert save["kwargs"]["json"] == {"live_high": False, "ring_high": True}



def test_the_api_saves_only_the_views_given() -> None:
    body = '{"ok": true, "live_high": false}'
    session = _QueuedSession([(200, body)])
    api = _maintenance_api(session)
    assert asyncio.run(api.async_video_resolution(live_high=False)) == json.loads(body)
    (save,) = session.requests
    assert save["args"] == ("POST", "http://agent.local:8080/api/v1/maintenance/video-resolution")
    assert save["kwargs"]["json"] == {"live_high": False}


# A Qt 4 station other than 1.7.19 and 2.0.2 (e.g. 1.7.17):
# Live view as with the former Camera resolution select, no Doorbell calls.
def test_a_station_with_live_view_only_shows_and_saves_that_field() -> None:
    async def exercise() -> None:
        api = SimpleNamespace(async_video_resolution=AsyncMock(side_effect=[
            {"ok": True, "live_high": True}, {"ok": True, "live_high": True},
            {"ok": True, "live_high": True}, {"ok": True, "live_high": False},
        ]))
        entry = _station(api, ring=False)
        flow = _options_flow(entry)
        menu = (await flow.async_step_video())["menu_options"]
        assert menu[0] == "picture_quality"
        menu = (await flow.async_step_picture_quality())["menu_options"]
        assert menu[:2] == ["video_resolution", "camera_quality_high"]
        form = await flow.async_step_video_resolution()
        assert form["data_schema"]({}) == {"live_view": "high"}
        assert list(form["data_schema"].schema) == ["live_view"]
        result = await flow.async_step_video_resolution({"live_view": "low"})
        assert result["step_id"] == "picture_quality"
        assert await flow._finish_media() is None
        api.async_video_resolution.assert_awaited_with(live_high=False)

    asyncio.run(exercise())


def test_doorbell_calls_alone_is_shown_without_live_view() -> None:
    async def exercise() -> None:
        api = SimpleNamespace(async_video_resolution=AsyncMock(return_value={"ok": True, "ring_high": True}))
        entry = _station(api)
        entry.runtime_data.capabilities["maintenance"]["video_resolution_live"] = False
        form = await _options_flow(entry).async_step_video_resolution()
        assert form["data_schema"]({}) == {"doorbell_calls": "high"}

    asyncio.run(exercise())


@pytest.mark.parametrize("path", [INTEGRATION / "strings.json", *sorted((INTEGRATION / "translations").glob("*.json"))],
                         ids=lambda path: path.name)
def test_every_language_names_the_video_resolution(path: Path) -> None:
    texts = json.loads(path.read_text(encoding="utf-8"))
    step = texts["options"]["step"]["video_resolution"]
    assert step["title"] and step["description"]
    for field in ("live_view", "doorbell_calls"):
        assert step["data"][field] and step["data_description"][field]
    assert set(texts["selector"]["video_resolution"]["options"]) == {"high", "low"}
    assert "sip_video_high" not in texts["options"]["step"]
    assert "camera_resolution" not in texts["entity"]["select"]


# Live view sets the station camera and, where the station sends its High
# stream on (1.7.19 and 2.0.2), the outdoor-unit cameras: no text says they
# always use Low.
LIVE_VIEW = {
    "strings.json": "The station camera and, where supported, the outdoor-unit cameras you open in Home Assistant.",
    "en.json": "The station camera and, where supported, the outdoor-unit cameras you open in Home Assistant.",
    "de.json": "Die Stationskamera und, sofern die Station es unterstützt, die Kameras der Außenstellen, "
               "die du in Home Assistant öffnest.",
    "es.json": "La cámara de la estación y, si la estación lo admite, las cámaras de las unidades exteriores "
               "que abres en Home Assistant.",
    "fr.json": "La caméra de la station et, si la station le permet, les caméras des unités extérieures "
               "ouvertes dans Home Assistant.",
    "it.json": "La telecamera della stazione e, dove supportato, le telecamere delle unità esterne "
               "aperte in Home Assistant.",
}
UNIT_CAMERAS = {
    "strings.json": "outdoor-unit cameras", "en.json": "outdoor-unit cameras", "de.json": "Kameras der Außenstellen",
    "es.json": "unidades exteriores", "fr.json": "unités extérieures", "it.json": "unità esterne",
}


@pytest.mark.parametrize("path", [INTEGRATION / "strings.json", *sorted((INTEGRATION / "translations").glob("*.json"))],
                         ids=lambda path: path.name)
def test_live_view_names_the_station_and_the_outdoor_unit_cameras(path: Path) -> None:
    step = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]["video_resolution"]
    assert step["data_description"]["live_view"].startswith(LIVE_VIEW[path.name])
    assert UNIT_CAMERAS[path.name] not in step["description"]


# Camera quality (High) applies to the views set to High under Video
# resolution; Camera quality (Low) to those set to Low.
LOW_VIEWS = {
    "strings.json": "For the views set to Low under Video resolution.",
    "en.json": "For the views set to Low under Video resolution.",
    "de.json": "Für die Ansichten, die unter Videoauflösung auf Low stehen.",
    "es.json": "Para las vistas en Low en Resolución de vídeo.",
    "fr.json": "Pour les vues réglées sur Low dans Résolution vidéo.",
    "it.json": "Per le viste impostate su Low in Risoluzione video.",
}


@pytest.mark.parametrize("path", [INTEGRATION / "strings.json", *sorted((INTEGRATION / "translations").glob("*.json"))],
                         ids=lambda path: path.name)
def test_camera_quality_names_the_views_of_each_stream(path: Path) -> None:
    steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
    resolution = steps["video_resolution"]
    menu = steps["picture_quality"]["menu_option_descriptions"]
    for high in (menu["camera_quality_high"], steps["camera_quality_high"]["description"].split("\n")[0]):
        assert resolution["title"] in high and resolution["data"]["live_view"] in high
        assert resolution["data"]["doorbell_calls"].lower() in high.lower()
    assert menu["camera_quality_low"] == LOW_VIEWS[path.name]
    assert steps["camera_quality_low"]["description"].startswith(LOW_VIEWS[path.name] + " ")
    for key in ("camera_quality_high", "camera_quality_low"):
        assert "SIP" not in menu[key] and "SIP" not in steps[key]["description"]


MENU = {
    "strings.json": "High or Low for the station camera and, where supported, the outdoor-unit cameras and doorbell calls.",
    "en.json": "High or Low for the station camera and, where supported, the outdoor-unit cameras and doorbell calls.",
    "de.json": "High oder Low für die Stationskamera und, sofern die Station es unterstützt, "
               "für die Kameras der Außenstellen und Klingelrufe.",
    "es.json": "High o Low para la cámara de la estación y, si la estación lo admite, "
               "las cámaras de las unidades exteriores y las llamadas del timbre.",
    "fr.json": "High ou Low pour la caméra de la station et, si la station le permet, "
               "les caméras des unités extérieures et les appels de sonnette.",
    "it.json": "High o Low per la telecamera della stazione e, dove supportato, "
               "le telecamere delle unità esterne e le chiamate del campanello.",
}


@pytest.mark.parametrize("path", [INTEGRATION / "strings.json", *sorted((INTEGRATION / "translations").glob("*.json"))],
                         ids=lambda path: path.name)
def test_the_menu_names_the_two_views_video_resolution_sets(path: Path) -> None:
    steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
    assert steps["picture_quality"]["menu_option_descriptions"]["video_resolution"] == MENU[path.name]


# Where the station supports Doorbell calls, in each language.
WHERE_SUPPORTED = {
    "strings.json": "where supported", "en.json": "where supported",
    "de.json": "sofern die Station es unterstützt", "es.json": "si la estación lo admite",
    "fr.json": "si la station le permet", "it.json": "dove supportato",
}


# A Qt 4 station other than 1.7.19 and 2.0.2 (e.g. 1.7.17)
# offers Live view alone, for its station camera. The texts it shows are fixed
# strings, so they must not promise doorbell calls or outdoor-unit cameras on
# High: every mention carries the condition.
@pytest.mark.parametrize("path", [INTEGRATION / "strings.json", *sorted((INTEGRATION / "translations").glob("*.json"))],
                         ids=lambda path: path.name)
def test_a_live_view_only_station_is_not_promised_doorbell_calls(path: Path) -> None:
    async def shown() -> list[str]:
        flow = _options_flow(_station(None, ring=False))
        return (await flow.async_step_picture_quality())["menu_options"]

    menu_options = asyncio.run(shown())
    assert {"video_resolution", "camera_quality_high"} <= set(menu_options)
    steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
    doorbell_calls = steps["video_resolution"]["data"]["doorbell_calls"].lower()
    menu = steps["picture_quality"]["menu_option_descriptions"]
    for text in (menu["video_resolution"], menu["camera_quality_high"],
                 steps["camera_quality_high"]["description"].split("\n")[0]):
        condition = text.find(WHERE_SUPPORTED[path.name])
        assert 0 < condition < text.lower().find(doorbell_calls), text
        assert text.lower().count(doorbell_calls) == 1, text
    # Outdoor-unit cameras on High need the same High stream as doorbell calls.
    for text in (menu["video_resolution"], menu["camera_quality_high"],
                 steps["video_resolution"]["data_description"]["live_view"]):
        assert 0 < text.find(WHERE_SUPPORTED[path.name]) < text.find(UNIT_CAMERAS[path.name]), text


def test_the_german_save_error_uses_the_model_s_article() -> None:
    # The station is "der C300X" / "der C100X", as in the other German texts.
    errors = json.loads((INTEGRATION / "translations/de.json").read_text(encoding="utf-8"))["options"]["error"]
    assert errors["camera_quality_failed"].startswith("Der {model} hat ")
