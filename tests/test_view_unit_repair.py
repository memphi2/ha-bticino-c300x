"""The Repair for an outdoor unit that does not answer the station camera's view request."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.bticino_c300x.camera_media.bridge_attributes import (
    dial_address,
    start_failures,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.repair_issues import (
    ALL_REPAIR_ISSUES,
    VIEW_UNIT_NO_ANSWER_ISSUE,
    repair_issue_id,
)
from tests.test_camera_view_changes import IDLE, _heartbeat, _station_camera

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "bticino_c300x"
LANGUAGES = ("en", "de", "es", "fr", "it")


def _status(station: Any = None, fixed: Any = None, **bridge: Any) -> dict[str, Any]:
    """An idle station whose agent reports its start records."""

    return {**IDLE, "bridge": {**IDLE["bridge"], "station_dial": "21",
                               "last_start_failure": {"station": station, "fixed": fixed}, **bridge}}


def _no_answer(address: str = "21", at: str = "2026-12-02T13:05:09Z") -> dict[str, Any]:
    return {"code": f"view_unit_no_answer:{address.replace('#', '_')}", "at": at, "address": address}


def _issue(hass: Any, camera: Any) -> Any:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, repair_issue_id(VIEW_UNIT_NO_ANSWER_ISSUE, camera._entry.entry_id))


def _run(tmp_path: Path, body: Any) -> None:
    async def run() -> None:
        hass, camera, api, _push, removers = await _station_camera(tmp_path)
        zone = dt_util.DEFAULT_TIME_ZONE
        try:
            await hass.config.async_set_time_zone("Europe/Rome")
            await body(hass, camera, api)
        finally:
            dt_util.set_default_time_zone(zone)
            for remove in removers:
                remove()
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_an_unanswered_unit_is_a_repair_with_its_address_and_local_time(tmp_path) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        assert _issue(hass, camera) is None
        api.status = _status(_no_answer())
        await camera._async_refresh_video_status()

        issue = _issue(hass, camera)
        assert issue is not None
        assert issue.translation_key == "view_unit_no_answer"
        assert issue.translation_placeholders == {
            "entry_title": "C300X", "model": "C300X", "address": "21", "time": "2026-12-02 14:05"}
        # Nothing Home Assistant can fix: the unit's address is set on the station.
        assert issue.is_fixable is False
        assert issue.is_persistent is False
        assert issue.severity is ir.IssueSeverity.WARNING
        assert issue.learn_more_url is None
        assert issue.data == {"entry_id": camera._entry.entry_id, "issue_type": "view_unit_no_answer"}

    _run(tmp_path, body)


def test_the_address_is_the_dialed_one_with_its_hash(tmp_path) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = _status(_no_answer("20#2"))
        await camera._async_refresh_video_status()
        assert _issue(hass, camera).translation_placeholders["address"] == "20#2"

    _run(tmp_path, body)


@pytest.mark.parametrize("station", [
    None,
    # Another failure of the station path replaced it: not this Repair's.
    {"code": "ondemand_sip_setup_failed:answer_486", "at": "2026-12-02T13:06:00Z", "address": "21"},
    {"code": "talkback_start_failed", "at": "2026-12-02T13:06:00Z", "address": "21"},
])
def test_the_repair_ends_when_the_station_record_ends(tmp_path, station) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = _status(_no_answer())
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is not None

        api.status = _status(station)
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is None

    _run(tmp_path, body)


def test_only_the_station_record_counts_never_last_error_or_a_fixed_path(tmp_path) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        # last_error is cleared by any session and may name an older start.
        api.status = _status(
            None, {"code": "scoped_sip_answer_481", "at": "2026-12-02T13:05:09Z", "address": "21"},
            last_error="view_unit_no_answer:21", last_error_at="2026-12-02T13:05:09Z",
            last_block_reason="view_unit_retry_wait")
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is None

        # And it does not end the Repair while the record stands.
        api.status = _status(_no_answer(), last_error=None)
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is not None

    _run(tmp_path, body)


@pytest.mark.parametrize("bridge", [
    {},
    {"last_start_failure": None},
    {"last_start_failure": "view_unit_no_answer:21"},
])
def test_a_status_without_the_record_changes_nothing(tmp_path, bridge) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = {**IDLE, "bridge": {**IDLE["bridge"], **bridge}}
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is None

        api.status = _status(_no_answer())
        await camera._async_refresh_video_status()
        api.status = {**IDLE, "bridge": {**IDLE["bridge"], **bridge}}
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is not None

    _run(tmp_path, body)


@pytest.mark.parametrize("record", [
    {"code": "view_unit_no_answer:21", "at": "2026-12-02T13:05:09Z", "address": None},
    {"code": "view_unit_no_answer:21", "at": "2026-12-02T13:05:09Z", "address": "front door"},
    {"code": "view_unit_no_answer:21", "at": "yesterday", "address": "21"},
    {"code": "view_unit_no_answer", "at": "2026-12-02T13:05:09Z", "address": "21"},
    {"code": "View unit no answer: 21", "at": "2026-12-02T13:05:09Z", "address": "21"},
])
def test_a_record_that_names_no_address_or_time_is_no_repair(tmp_path, record) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = _status(record)
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is None

    _run(tmp_path, body)


def test_the_reads_the_camera_does_anyway_carry_the_repair(tmp_path) -> None:
    """No poll of its own: a read that is not applied to the camera, and the
    heartbeat's read while the camera holds a view the agent no longer has."""

    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = _status(_no_answer())
        await camera._async_refresh_video_status(apply_status=False)
        assert _issue(hass, camera) is not None

        api.status = _status(None)
        camera._view_read_failed = True
        await _heartbeat(hass, camera)
        assert _issue(hass, camera) is None

    _run(tmp_path, body)


def test_an_older_read_that_answers_last_does_not_bring_the_repair_back(tmp_path) -> None:
    async def body(hass: Any, camera: Any, api: Any) -> None:
        api.status = _status(_no_answer())
        api.hold = asyncio.Event()
        release = api.hold
        older = asyncio.ensure_future(camera._async_refresh_video_status())
        await asyncio.sleep(0)

        api.status = _status(None)
        await camera._async_refresh_video_status()
        assert _issue(hass, camera) is None

        release.set()
        assert (await older)["bridge"]["last_start_failure"]["station"] is not None
        assert _issue(hass, camera) is None

    _run(tmp_path, body)


def test_the_repair_is_cleared_with_its_entry() -> None:
    assert VIEW_UNIT_NO_ANSWER_ISSUE in ALL_REPAIR_ISSUES


def test_start_failures_keep_only_fields_of_the_agents_form() -> None:
    assert start_failures({}) is None
    assert start_failures({"last_start_failure": None}) is None
    assert start_failures({"last_start_failure": {"station": None, "fixed": None}}) == {
        "station": None, "fixed": None}
    assert start_failures({"last_start_failure": {
        "station": {"code": "view_unit_no_answer:20_2", "at": "2026-12-02T13:05:09Z", "address": "20#2"},
        "fixed": {"code": "scoped_sip_answer_481", "at": "2026-12-02 13:05", "address": "user@host"},
        "other": {"code": "x"},
    }}) == {
        "station": {"code": "view_unit_no_answer:20_2", "at": "2026-12-02T13:05:09Z", "address": "20#2"},
        "fixed": {"code": "scoped_sip_answer_481", "at": None, "address": None},
    }
    assert start_failures({"last_start_failure": {"station": {"code": "free text, not a code"}}}) == {
        "station": {"code": None, "at": None, "address": None}, "fixed": None}


@pytest.mark.parametrize(("value", "address"), [
    ("21", "21"), ("20#2", "20#2"), ("4000", "4000"),
    ("", None), ("#2", None), ("20_2", None), ("door", None), (21, None), (None, None), ("2" * 24, None),
])
def test_a_dialed_address_is_digits_and_hashes(value, address) -> None:
    assert dial_address(value) == address


def test_the_repair_text_exists_in_every_language_with_the_same_placeholders() -> None:
    files = [INTEGRATION / "strings.json", *(INTEGRATION / "translations" / f"{language}.json"
                                             for language in LANGUAGES)]
    for path in files:
        issue = json.loads(path.read_text(encoding="utf-8"))["issues"]["view_unit_no_answer"]
        assert set(issue) == {"title", "description"}, path.name
        assert set(re.findall(r"{(\w+)}", issue["title"])) == {"entry_title", "address"}, path.name
        assert set(re.findall(r"{(\w+)}", issue["description"])) == {
            "entry_title", "model", "address", "time"}, path.name
        # hassfest refuses URLs in translation strings.
        assert "://" not in issue["title"] + issue["description"], path.name
    texts = [json.loads(path.read_text(encoding="utf-8"))["issues"]["view_unit_no_answer"]["description"]
             for path in files[2:]]
    assert len(set(texts)) == len(texts)


def test_the_troubleshooting_page_names_the_repair_by_its_title() -> None:
    title = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))[
        "issues"]["view_unit_no_answer"]["title"].removeprefix("{entry_title}: ").replace("{address}", "...")
    page = " ".join((ROOT / "docs/classe-300x/4-troubleshooting.md").read_text(encoding="utf-8").split())
    # In the steps for a stream without a picture, and its row with what to check.
    assert page.count(f"**{title}**") == 2
    assert f"| Repairs: **{title}** | " in page
    assert "power and is connected to the bus" in page
