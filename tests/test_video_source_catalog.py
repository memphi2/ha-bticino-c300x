"""The card's video source catalog is station-scoped and cannot activate a device."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x._api_media import _ApiMediaMixin
from custom_components.bticino_c300x.api_errors import C300XAgentApiResponseError


def test_catalog_keeps_independent_camera_types_and_permits_no_implicit_target() -> None:
    item = {"id": "tvcc_20_2", "type": "tvcc", "where": "20#2", "name": "Drive", "executable": True}
    vde = {**item, "id": "vde_camera_20_2", "type": "vde_camera", "name": "Door view"}
    api = Mock(spec=_ApiMediaMixin)
    api._request_json = AsyncMock(return_value={"ok": True, "items": [
        item, vde, {**item, "id": "tvcc_20"}, {**item, "type": "lock"}, {"id": "20"},
        {**item, "id": "tvcc_21", "where": "21", "executable": 1},
    ]})
    entries = asyncio.run(_ApiMediaMixin.async_video_sources(api))["items"]
    assert entries == [item, vde, {**item, "id": "tvcc_21", "where": "21", "executable": False}]
    api._request_json.assert_awaited_once_with("GET", "/api/v1/cameras")


def test_malformed_video_inventory_is_not_a_successful_empty_list() -> None:
    api = Mock(spec=_ApiMediaMixin)
    api._request_json = AsyncMock(return_value={"ok": False, "items": []})
    with pytest.raises(C300XAgentApiResponseError):
        asyncio.run(_ApiMediaMixin.async_video_sources(api))
