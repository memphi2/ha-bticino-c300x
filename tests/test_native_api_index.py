"""The endpoint index of native_agent/API.md names every route the agent answers."""

from __future__ import annotations

import re
from pathlib import Path

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


def _index_paths() -> set[str]:
    rows = [line for line in (NATIVE / "API.md").read_text(encoding="utf-8").splitlines() if line.startswith("| `")]
    return {match.group(1) for row in rows for match in re.finditer(r"`(/api/v1/[^`]*)`", row)}


def test_every_literal_route_is_in_the_index() -> None:
    routes = {
        match.group(1)
        for source in (NATIVE / "src").glob("*.[ch]")
        for match in re.finditer(r'"(/api/v1/[A-Za-z0-9_\-/.{}]*[A-Za-z0-9_\-.{}])"', source.read_text(encoding="utf-8"))
    }
    assert sorted(routes - _index_paths()) == []


def test_panel_upgrade_routes_are_in_the_index() -> None:
    # The agent builds these paths from the panel prefix and an action.
    assert {"/api/v1/panel/session", "/api/v1/panel/resume"} <= _index_paths()


def test_the_unit_unlock_routes_are_in_the_index() -> None:
    paths = _index_paths()
    for action in ("unlock", "unlock-call", "unlock-recorded-ring"):
        assert f"/api/v1/outdoor-units/{{unit_id}}/actions/{action}" in paths, action


def test_the_subscription_listing_is_documented_with_its_callback_url() -> None:
    api = (NATIVE / "API.md").read_text(encoding="utf-8")
    http = (NATIVE / "src/http.c").read_text(encoding="utf-8")
    assert '{\\"id\\":%s,\\"callback_url\\":%s,' in http
    assert "private callback URLs" not in api
    listing = api.split("### `GET /api/v1/events/subscriptions`", 1)[1].split("###", 1)[0]
    assert "`callback_url`" in listing
