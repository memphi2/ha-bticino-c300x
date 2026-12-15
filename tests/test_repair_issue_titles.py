"""Every Repair names the station entry it belongs to in its title.

With two stations in one Home Assistant, two Repairs of the same kind sat side
by side with the same title ("C300X device agent update required") and could
not be told apart. Each title, and each fix-flow step title, now starts with
the entry's title.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x import c100x_display_activation, repair_issues

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
TEXTS = {
    "strings": INTEGRATION / "strings.json",
    **{lang: INTEGRATION / "translations" / f"{lang}.json" for lang in ("en", "de", "it", "fr", "es")},
}
# French typography puts a space before the colon.
PREFIX = {"fr": "{entry_title} : "}


def _issues(language: str) -> dict:
    return json.loads(TEXTS[language].read_text(encoding="utf-8"))["issues"]


def _titles(issue: dict) -> list[str]:
    steps = issue.get("fix_flow", {}).get("step", {})
    return [issue["title"], *(step["title"] for step in steps.values() if "title" in step)]


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_every_repair_title_starts_with_its_entry(language: str) -> None:
    prefix = PREFIX.get(language, "{entry_title}: ")
    for key, issue in _issues(language).items():
        for title in _titles(issue):
            assert title.startswith(prefix), (key, title)
            # The entry names the station; the model next to it said it twice.
            assert "{model}" not in title, (key, title)
            assert title.count("{entry_title}") == 1, (key, title)


def test_every_issue_with_a_text_is_one_the_integration_raises() -> None:
    raised = repair_issues.ALL_REPAIR_ISSUES | {
        repair_issues.DEVICE_DISPLAY_FOLLOWUP_TRANSLATION,
        repair_issues.CALLBACK_CERTIFICATE_UNTRUSTED_HTTPS_ONLY,
        f"{repair_issues.FOREIGN_ACTIVE_ROUTE_ISSUE}_c100x",
    }
    assert set(_issues("strings")) == raised


def _render(language: str, created: dict) -> str:
    title = _issues(language)[created["translation_key"]]["title"]
    return title.format(**created["translation_placeholders"])


def _agent_update_entry(entry_id: str, title: str) -> SimpleNamespace:
    update_state = SimpleNamespace(
        update_required=True,
        repair_fixable=True,
        repair_placeholders={"installed_version": "3.2.2", "available_version": "3.2.4"},
    )
    return SimpleNamespace(
        entry_id=entry_id,
        title=title,
        data={},
        options={},
        runtime_data=SimpleNamespace(agent_info={"model": "C300X"}, agent_update_state=update_state),
    )


def test_two_stations_get_two_agent_update_repairs_that_name_them(monkeypatch) -> None:
    created: list[dict] = []
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", lambda **values: created.append(values))
    for entry in (_agent_update_entry("e82", "C300X 82"), _agent_update_entry("e60", "C300X 60")):
        repair_issues._sync_device_agent_update_issue(SimpleNamespace(), entry)

    assert [issue["issue_id"] for issue in created] == [
        "device_agent_update_required_e82", "device_agent_update_required_e60",
    ]
    assert _render("en", created[0]) == "C300X 82: Device agent update required"
    assert _render("en", created[1]) == "C300X 60: Device agent update required"
    assert _render("de", created[1]) == "C300X 60: Device-Agent muss aktualisiert werden"
    for language in TEXTS:
        first, second = (_render(language, issue) for issue in created)
        assert first != second, language
        assert "C300X 82" in first and "C300X 60" in second, language
        # The fix flow's steps read the issue's placeholders as well.
        steps = _issues(language)["device_agent_update_required"]["fix_flow"]["step"]
        for step in steps.values():
            assert step["title"].format(**created[1]["translation_placeholders"]).startswith("C300X 60"), language


@pytest.mark.parametrize("status", [
    {"boot_check": "unreadable"},
    {"status_known": True, "last_result": "rolled_back", "phase": "stock"},
])
def test_two_stations_get_two_c100x_display_repairs_that_name_them(monkeypatch, status) -> None:
    created: list[dict] = []

    def create(hass, domain, issue_id, **values):
        created.append({"issue_id": issue_id, **values})

    monkeypatch.setattr(c100x_display_activation.ir, "async_create_issue", create)
    monkeypatch.setattr(c100x_display_activation.ir, "async_delete_issue", lambda *args: None)
    for entry_id, title in (("e1", "Front door"), ("e2", "Back door")):
        entry = SimpleNamespace(entry_id=entry_id, title=title)
        c100x_display_activation.async_sync_c100x_display_issues(SimpleNamespace(), entry, status)

    assert len(created) == 2
    for language in TEXTS:
        first, second = (_render(language, issue) for issue in created)
        assert first.startswith("Front door") and second.startswith("Back door"), language
        assert re.sub("^Front door", "", first) == re.sub("^Back door", "", second), language
