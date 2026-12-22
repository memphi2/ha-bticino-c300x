"""Each station reads its own model name.

The texts name the model through ``{model}``; a C100X reads the ``_c100x``
twin of a step or key where one exists. Neither model reads the other's name
outside the few texts that name it on purpose.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import ServiceValidationError

from custom_components.bticino_c300x.config_flow import (
    BticinoC300XConfigFlow,
    BticinoC300XOptionsFlow,
)
from custom_components.bticino_c300x.model_names import EITHER

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
LANGUAGES = {
    "base": INTEGRATION / "strings.json",
    **{lang: INTEGRATION / "translations" / f"{lang}.json" for lang in ("en", "de", "it", "fr")},
}
ALL_LANGUAGES = {**LANGUAGES, "es": INTEGRATION / "translations" / "es.json"}


def _leaves(value: object, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], str]:
    if isinstance(value, str):
        return {path: value}
    found: dict[tuple[str, ...], str] = {}
    if isinstance(value, dict):
        for key, child in value.items():
            found.update(_leaves(child, (*path, key)))
    return found


def _load(lang: str) -> dict:
    return json.loads(ALL_LANGUAGES[lang].read_text(encoding="utf-8"))


def text(lang: str, *path: str, model: str) -> str:
    value: object = _load(lang)
    for key in path:
        value = value[key]  # type: ignore[index]
    assert isinstance(value, str)
    return value.replace("{model}", model)


# Texts that name the other model on purpose. A C300X never sees the C100X
# issue, and the SSH key fields list the firmware each key type works on.
C300X_MAY_NAME_C100X = frozenset({
    "config/step/bootstrap_install/data_description/bootstrap_ssh_key",
    "config/step/reauth_reinstall/data_description/bootstrap_ssh_key",
    "issues/c100x_display_rolled_back/description",
})
# A C100X does not reach Page 0 or the C300X core display hook; "C300X" is
# the status page's internal name on both; the callback texts cite where a
# behaviour was proven.
C100X_MAY_NAME_C300X = frozenset({
    "config/error/dashboard_page_name_reserved",
    "options/error/dashboard_page_name_reserved",
    "options/step/display/menu_option_descriptions/ha_dashboard_page",
    "options/step/ha_dashboard_page/description",
    "issues/device_display_followup_pending/fix_flow/abort/core_patch_unsupported",
    "issues/callback_address_unavailable/description",
    "issues/callback_https_unreachable/description",
})


def _twinned(path: tuple[str, ...], paths: set[tuple[str, ...]]) -> bool:
    """A C100X reads the ``_c100x`` twin of a step or key instead of this one."""

    return any(
        any(other[:i] == path[:i] and other[i] == f"{path[i]}_c100x" for other in paths)
        for i in range(len(path))
    )


def test_each_model_reads_only_its_own_name():
    for lang in ALL_LANGUAGES:
        texts = _leaves(_load(lang))
        paths = set(texts)
        for path, value in texts.items():
            key = "/".join(path)
            if any(part.endswith("_c100x") for part in path):
                c100x = value
                c300x = None
            else:
                c300x = value
                c100x = None if _twinned(path, paths) else value
            if c300x is not None and key not in C300X_MAY_NAME_C100X:
                assert "C100X" not in c300x.replace("C300X/C100X", ""), (lang, key)
            if c100x is not None and key not in C100X_MAY_NAME_C300X:
                assert "C300X" not in c100x.replace("C300X/C100X", ""), (lang, key)
    for exempt in C300X_MAY_NAME_C100X | C100X_MAY_NAME_C300X:
        assert tuple(exempt.split("/")) in _leaves(_load("base")), exempt


def _setup_flow(monkeypatch, info=None, hint=""):
    monkeypatch.setattr(config_entries.ConfigFlow, "async_show_form", lambda self, **values: values)
    monkeypatch.setattr(config_entries.ConfigFlow, "async_abort", lambda self, **values: values)
    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {"agent_host": "station.invalid"}
    flow._setup_agent_info = dict(info or {})
    flow._model_hint = hint
    flow._async_current_entries = lambda: []
    return flow


def test_setup_texts_name_the_model_the_device_reported(monkeypatch):
    for info, hint, model in (
        ({"model": "C300X"}, "", "C300X"),
        ({"model": "C100X"}, "", "C100X"),
        ({"display_kind": "qt5_ondisk"}, "", "C100X"),
        ({}, "C100X", "C100X"),
        ({}, "", EITHER),
    ):
        flow = _setup_flow(monkeypatch, info, hint)
        form = flow.async_show_form(step_id="user_features", errors={"base": "cannot_connect"})
        assert form["description_placeholders"] == {"model": model}, (info, hint)
        assert flow.async_abort(reason="cannot_connect")["description_placeholders"] == {"model": model}
    # A placeholder of the step itself stays.
    form = _setup_flow(monkeypatch).async_show_form(step_id="user", description_placeholders={"x": "1"})
    assert form["description_placeholders"] == {"model": EITHER, "x": "1"}

    assert text("en", "config", "step", "user_features", "title", model="C100X") == "BTicino C100X features"
    assert text("de", "config", "step", "user_features", "title", model="C100X") == "BTicino C100X Funktionen"
    assert text("en", "config", "step", "bootstrap_install", "data", "bootstrap_ssh_username", model="C100X") == (
        "C100X SSH user"
    )
    assert text("de", "config", "error", "invalid_auth", model="C100X") == (
        "Der C100X hat den Zugriffsschlüssel abgelehnt. Gib den aktuellen Schlüssel ein."
    )
    assert text("en", "config", "step", "user", "data", "agent_host", model=EITHER) == "Address of the C300X/C100X"


def test_a_new_c100x_entry_is_titled_after_its_model(monkeypatch):
    created = []
    monkeypatch.setattr(config_entries.ConfigFlow, "async_create_entry", lambda self, **values: created.append(values))
    for info, title, expected in (
        ({"model": "C100X"}, "BTicino C300X", "BTicino C100X"),
        ({"model": "C300X"}, "BTicino C300X", "BTicino C300X"),
        ({"model": "C100X"}, "Front door", "Front door"),
    ):
        _setup_flow(monkeypatch, info).async_create_entry(title=title, data={})
        assert created.pop()["title"] == expected


def test_reauth_and_reconfigure_name_the_model_of_their_entry(monkeypatch):
    c100x = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C100X"}))
    for source in ("reauth", "reconfigure"):
        flow = _setup_flow(monkeypatch)
        flow.context = {"source": source}
        monkeypatch.setattr(flow, "_get_reauth_entry", lambda: c100x, raising=False)
        monkeypatch.setattr(flow, "_get_reconfigure_entry", lambda: c100x, raising=False)
        assert flow.async_show_form(step_id="x")["description_placeholders"] == {"model": "C100X"}
        # An entry that is not loaded keeps the C300X text.
        monkeypatch.setattr(flow, "_get_reconfigure_entry", lambda: SimpleNamespace(), raising=False)
        monkeypatch.setattr(flow, "_get_reauth_entry", lambda: SimpleNamespace(), raising=False)
        assert flow.async_show_form(step_id="x")["description_placeholders"] == {"model": "C300X"}


C100X_ENTRY = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C100X"}), data={}, options={})
C300X_ENTRY = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C300X"}), data={}, options={})


def test_options_and_reconfigure_texts_name_the_model_of_the_entry(monkeypatch):
    for method in ("async_show_form", "async_show_menu", "async_abort"):
        monkeypatch.setattr(config_entries.OptionsFlow, method, lambda self, **values: values)
    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X"), (SimpleNamespace(), "C300X")):
        flow = BticinoC300XOptionsFlow(entry)
        assert flow.async_show_form(step_id="features")["description_placeholders"] == {"model": model}
        assert flow.async_show_menu(step_id="x", menu_options=[])["description_placeholders"] == {"model": model}
        assert flow.async_abort(reason="unsupported_display")["description_placeholders"] == {"model": model}

    assert "C100X" in text("en", "options", "step", "features", "data_description", "video_enabled", model="C100X")
    assert text("en", "options", "error", "camera_quality_unsupported", model="C100X") == (
        "This C100X does not offer the camera quality setting."
    )
    assert text("en", "config", "step", "reconfigure", "title", model="C100X") == "Reconfigure BTicino C100X"
    assert text("de", "config", "step", "reconfigure", "title", model="C100X") == "BTicino C100X neu konfigurieren"
    assert text("de", "config", "step", "reconfigure", "data", "agent_host", model="C100X") == "Adresse des C100X"


def test_repairs_name_the_model_of_their_entry(monkeypatch):
    from custom_components.bticino_c300x import repair_issues

    created = []
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", lambda **values: created.append(values))
    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X")):
        entry = SimpleNamespace(**vars(entry), entry_id="e1", title="Front door")
        repair_issues._create_issue(
            None, entry, "device_user_required", severity=repair_issues.ir.IssueSeverity.WARNING,
        )
        assert created.pop()["translation_placeholders"] == {"entry_title": "Front door", "model": model}

    # The title names the entry; the description names the model.
    assert text("en", "issues", "device_user_required", "title", model="C100X") == (
        "{entry_title}: Media user setup required"
    )
    assert text("de", "issues", "device_user_required", "title", model="C100X") == (
        "{entry_title}: Media-User-Setup erforderlich"
    )
    assert "C100X" in text("en", "issues", "device_user_required", "fix_flow", "step", "confirm", "description",
                           model="C100X")
    assert text(
        "en", "issues", "device_user_required", "fix_flow", "error", "device_not_registered", model="C100X",
    ).startswith("The C100X has not been added in the manufacturer's app yet.")


def test_exceptions_name_the_model_of_their_entry():
    from custom_components.bticino_c300x.exceptions import (
        home_assistant_error,
        service_validation_error,
    )
    from custom_components.bticino_c300x.use_cases.common import (
        ensure_text_memo_write_supported,
    )

    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X"), (None, "C300X")):
        err = service_validation_error("ring_capture_busy", entry=entry)
        assert err.translation_placeholders == {"model": model}
        err = home_assistant_error("agent_command_failed", {"x": "1"}, entry=entry)
        assert err.translation_placeholders == {"model": model, "x": "1"}
    from c100x_answering_capabilities import C100X

    entry = SimpleNamespace(**vars(C100X_ENTRY))
    entry.runtime_data = SimpleNamespace(agent_info={"model": "C100X"}, capabilities=dict(C100X))
    with pytest.raises(ServiceValidationError) as raised:
        ensure_text_memo_write_supported(entry)
    assert raised.value.translation_placeholders == {"model": "C100X"}
    # A C100X is refused in its own words.
    assert raised.value.translation_key == "text_memo_write_not_supported_c100x"
    for lang, word in (("en", "text memos"), ("de", "Text-Memos"), ("it", "memo testuali"), ("fr", "mémos texte")):
        message = text(lang, "exceptions", "text_memo_write_not_supported_c100x", "message", model="C100X")
        assert word in message and "C100X" in message and "agent" not in message.lower()
    assert _load("en")["exceptions"]["text_memo_write_not_supported_c100x"] == json.loads(
        LANGUAGES["base"].read_text())["exceptions"]["text_memo_write_not_supported_c100x"]


def test_a_c100x_has_no_memo_capability_left():
    from c100x_answering_capabilities import C100X, C300X

    from custom_components.bticino_c300x.capabilities import (
        events_for_capabilities,
        gate_capabilities,
        memo_text_write_supported,
        memos_supported,
    )

    c100x = gate_capabilities(dict(C100X), doorbell_video_enabled=True)
    assert not memos_supported(c100x) and not memo_text_write_supported(c100x)
    assert "memos.changed" not in events_for_capabilities(c100x)
    c300x = gate_capabilities(dict(C300X), doorbell_video_enabled=True)
    assert c300x["memos"] == C300X["memos"] and "memos.changed" in events_for_capabilities(c300x)

    assert text("en", "exceptions", "text_memo_write_not_supported", "message", model="C100X") == (
        "Writing a text memo is not supported by the installed C100X device agent."
    )
    assert text("de", "exceptions", "agent_command_failed", "message", model="C100X").count("C100X") == 1
    # The integration's own name stays.
    assert text("en", "exceptions", "entry_not_loaded", "message", model="C100X").startswith("The BTicino C300X/C100X entry")


@pytest.mark.parametrize("entry", [C100X_ENTRY, C300X_ENTRY], ids=["C100X", "C300X"])
def test_the_memo_capability_alone_decides_on_text_memos(entry):
    """No model check: what the agent reports is offered, on either model."""

    from custom_components.bticino_c300x.capabilities import gate_capabilities
    from custom_components.bticino_c300x.use_cases.common import (
        ensure_text_memo_write_supported,
    )

    memos = {"memos": {"supported": True, "text": True, "write_text": True}}
    loaded = SimpleNamespace(**vars(entry))
    loaded.runtime_data = SimpleNamespace(
        agent_info=dict(entry.runtime_data.agent_info), capabilities=gate_capabilities(memos, doorbell_video_enabled=True),
    )
    assert loaded.runtime_data.capabilities["memos"] == memos["memos"]
    ensure_text_memo_write_supported(loaded)
    loaded.runtime_data.capabilities = {"memos": {**memos["memos"], "supported": False, "write_text": False}}
    with pytest.raises(ServiceValidationError):
        ensure_text_memo_write_supported(loaded)


def test_the_c100x_reads_its_own_display_mechanism(monkeypatch):
    """The C100X has no Display patch and no screen reload: its pages come with one reboot."""

    from custom_components.bticino_c300x.config_flow_dashboard import dashboard_schema
    from custom_components.bticino_c300x.exceptions import service_validation_error

    for method in ("async_show_form", "async_show_menu"):
        monkeypatch.setattr(config_entries.OptionsFlow, method, lambda self, **values: values)
    for step in ("dashboard", "display", "init", "features"):
        c100x = BticinoC300XOptionsFlow(C100X_ENTRY).async_show_form(step_id=step)["step_id"]
        assert c100x == (step if step == "features" else f"{step}_c100x")
        assert BticinoC300XOptionsFlow(C300X_ENTRY).async_show_menu(step_id=step, menu_options=[])["step_id"] == step
    for step in ("user_dashboard",):
        assert _setup_flow(monkeypatch, {"model": "C100X"}).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert _setup_flow(monkeypatch, {"model": "C300X"}).async_show_form(step_id=step)["step_id"] == step
    # A submitted twin form lands in the step that showed it.
    for flow, twin, step in (
        (BticinoC300XConfigFlow(), "user_dashboard_c100x", "user_dashboard"),
        (BticinoC300XOptionsFlow(C100X_ENTRY), "dashboard_c100x", "dashboard"),
    ):
        async def original(user_input, step=step):
            return (step, user_input)

        monkeypatch.setattr(flow, f"async_step_{step}", original)
        assert asyncio.run(getattr(flow, f"async_step_{twin}")({"a": 1})) == (step, {"a": 1})

    # Alarmo: the C100X opens it from an item of the station's main menu, not from a home page button.
    for step in ("dashboard_alarm",):
        assert BticinoC300XOptionsFlow(C100X_ENTRY).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert BticinoC300XOptionsFlow(C300X_ENTRY).async_show_form(step_id=step)["step_id"] == step
    for step in ("user_dashboard_alarm",):
        assert _setup_flow(monkeypatch, {"model": "C100X"}).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert _setup_flow(monkeypatch, {"model": "C300X"}).async_show_form(step_id=step)["step_id"] == step
    for flow, step in (
        (BticinoC300XConfigFlow(), "user_dashboard_alarm"),
        (BticinoC300XOptionsFlow(C100X_ENTRY), "dashboard_alarm"),
    ):
        async def original_alarm(user_input, step=step):
            return (step, user_input)

        monkeypatch.setattr(flow, f"async_step_{step}", original_alarm)
        assert asyncio.run(getattr(flow, f"async_step_{step}_c100x")({"a": 1})) == (step, {"a": 1})
    menu_word = {"base": "main menu", "en": "main menu", "de": "Hauptmenü", "it": "menu principale", "fr": "menu principal"}
    old_words = ("Display patch", "Display-Patch", "patch display", "home page", "Startseite", "pagina iniziale",
                 "page d'accueil", "Alarm page", "Alarm-Seite", "pagina Allarme", "page Alarme", "Alarm button", "Button Alarm",
                 "Der Button", "pulsante Allarme", "bouton Alarme")
    for lang in LANGUAGES:
        data = _load(lang)
        for area, step in (("config", "user_dashboard_alarm"), ("options", "dashboard_alarm")):
            twin, original = data[area]["step"][f"{step}_c100x"], data[area]["step"][step]
            assert twin["title"] == "Alarmo" and twin["data"] == original["data"], (lang, step)
            assert set(twin["data_description"]) == set(original["data_description"])
            words = json.dumps(twin, ensure_ascii=False)
            assert menu_word[lang] in twin["description"] and menu_word[lang] in twin["data_description"]["alarm_entity_id"]
            assert "{model}" in twin["description"] and "C300X" not in words
            assert not [word for word in old_words if word in words], (lang, step)
        display = json.dumps(data["options"]["step"]["display_c100x"], ensure_ascii=False)
        assert data["options"]["step"]["display_c100x"]["menu_options"]["dashboard_alarm"] == "Alarmo"
        assert not [word for word in old_words[5:] if word in display], lang

    for entry, suffix in ((C100X_ENTRY, "_c100x"), (C300X_ENTRY, ""), (None, "")):
        for key in ("display_disabled", "gui_function_patch_required"):
            assert service_validation_error(key, entry=entry).translation_key == key + suffix
        assert service_validation_error("ring_capture_busy", entry=entry).translation_key == "ring_capture_busy"

    fields = {str(key) for key in dashboard_schema(home_buttons=False).schema}
    reboot = {"base": "reboot", "en": "reboot", "de": "Neustart", "it": "riavvio", "fr": "redémarrage"}
    button = {"base": "Activate display pages", "en": "Activate display pages", "de": "Displayseiten aktivieren",
              "it": "Attiva pagine del display", "fr": "Activer les pages de l'écran"}
    for lang in LANGUAGES:
        data = _load(lang)
        twins = (
            data["config"]["step"]["user_dashboard_c100x"], data["options"]["step"]["dashboard_c100x"],
        )
        for twin in twins:
            assert set(twin["data"]) == set(twin["data_description"]) == fields, lang
            for value in (twin["description"], twin["data_description"]["device_ui_enabled"]):
                assert "C100X" in value and "C300X" not in value and "60" not in value, (lang, value)
                assert reboot[lang] in value and button[lang] in value, (lang, value)
            assert "{qml_patch_status}" not in twin["description"]
        options = data["options"]["step"]
        assert "C300X" not in json.dumps(options["display_c100x"]) + json.dumps(options["init_c100x"])
        assert set(options["init_c100x"]["menu_options"]) == set(options["init"]["menu_options"])
        assert set(options["display_c100x"]["menu_options"]) == set(options["display"]["menu_options"]) - {
            "display_mode", "ha_dashboard_page", "panel_pages", "display_controls",
        }
        for key in ("display_disabled_c100x", "gui_function_patch_required_c100x"):
            message = data["exceptions"][key]["message"]
            assert "C100X" in message and button[lang] in message, (lang, key)
    assert _load("en")["options"]["step"]["init_c100x"]["title"] == "C100X settings"
    assert _load("de")["options"]["step"]["init_c100x"]["title"] == "C100X-Einstellungen"
    assert _load("en")["options"]["step"]["display_c100x"]["menu_option_descriptions"]["dashboard"] == (
        _load("en")["options"]["step"]["display"]["menu_option_descriptions"]["dashboard"]
    )


def test_global_texts_name_no_model():
    """Service names are the same for every station; only the integration name stays."""

    for lang in LANGUAGES:
        for service, value in _load(lang)["services"].items():
            for field in _leaves(value).values():
                assert "C300X" not in field.replace("BTicino C300X/C100X", "") and "C100X" not in field, (lang, service)
    assert _load("en")["services"]["capture_doorbell_call"]["name"] == "Capture doorbell video"
    assert _load("de")["services"]["capture_doorbell_call"]["name"] == "Türvideo aufnehmen"


def test_the_c100x_reads_how_its_pages_are_changed():
    """The C100X has no favourites bar: its pages follow one another and end in EXIT."""

    for lang in LANGUAGES:
        data = _load(lang)
        for area, step in (("config", "user_dashboard"), ("options", "dashboard")):
            twin = data[area]["step"][f"{step}_c100x"]["data_description"]["dashboard_navigation"]
            original = data[area]["step"][step]["data_description"]["dashboard_navigation"]
            assert "EXIT" in twin and "{model}" in twin and "EXIT" not in original, (lang, step)


# German names the station "der C300X" / "der C100X" (der
# Videosprechanlage-Monitor), always one station: the rule assumes {model} in
# the singular (some forms it rejects are right for the plural). Only rules
# that are always right for the masculine singular: no feminine or neuter
# article directly before {model}; no "der" after a dative preposition ("seit"
# is also a conjunction and is left out) or after für, auf or in; no "den"
# after mit, zu, von, bei or aus; no "ein" after für; no imperative "starte
# der". A compound such as "die {model}-Adresse" or "die {model} Display-GUI"
# takes the article of its last part (a noun follows) and stays.
_MODEL = r"\s+\{model\}(?!-|\s+[A-ZÄÖÜ])"
WRONG_GERMAN_ARTICLE = re.compile(
    r"\b(?:[Dd]ie|[Dd]iese|[Ee]ine|[Ee]iner|[Dd]as|[Dd]eine|[Kk]eine|[Ii]hre|[Zz]ur)" + _MODEL
    + r"|\b(?:[Mm]it|[Zz]u|[Vv]on|[Bb]ei|[Nn]ach|[Aa]us|[Ff]ür|[Aa]uf|[Ii]n)\s+der" + _MODEL
    + r"|\b[Ff]ür\s+ein" + _MODEL
    + r"|\b(?:[Mm]it|[Zz]u|[Vv]on|[Bb]ei|[Aa]us)\s+den" + _MODEL
    + r"|\b[Ss]tarte\s+der" + _MODEL
)


@pytest.mark.parametrize(("sentence", "wrong"), [
    ("Die {model} hat keine Text-Memos.", True),
    ("Diese {model} bietet die Einstellung nicht an.", True),
    ("Eine {model} ist nicht erreichbar.", True),
    ("Die Adresse einer {model} fehlt.", True),
    ("Lade das {model} neu.", True),
    ("Deine {model} ist nicht erreichbar.", True),
    ("Keine {model} antwortet unter dieser Adresse.", True),
    ("Ihre {model} antwortet nicht.", True),
    ("Gehe zur {model}.", True),
    ("Verbinde dich mit der {model}.", True),
    ("Die Antwort von der {model} fehlt.", True),
    ("Melde dich bei den {model} an, der gerade läuft.", True),
    ("Kopiere die Datei aus den {model}, der sie gespeichert hat.", True),
    ("Der Schlüssel für der {model} fehlt.", True),
    ("Das ist ein Update für ein {model}.", True),
    ("Die Datei liegt auf der {model}.", True),
    ("Die Datei liegt in der {model}.", True),
    ("Starte der {model} neu.", True),
    ("Der {model} hat keine Text-Memos.", False),
    ("Dieser {model} bietet die Einstellung nicht an.", False),
    ("Danach startet der {model} neu.", False),
    # "seit" is also a conjunction: a nominative follows.
    ("Seit der {model} läuft, geht es.", False),
    ("So erreichen sich Home Assistant und der {model}.", False),
    ("Starte den {model} neu.", False),
    ("Verbinde dich mit dem {model}.", False),
    ("Melde dich beim {model} an.", False),
    ("Home Assistant schaltet vom {model} aus.", False),
    ("Gehe zum {model}.", False),
    ("Der Schlüssel für den {model} fehlt.", False),
    ("Das ist ein Update für einen {model}.", False),
    ("Die Datei liegt auf dem {model}.", False),
    ("Die Datei liegt im {model}.", False),
    ("Öffne die Seite auf der {model}-Oberfläche.", False),
    ("Die Adresse des {model} fehlt.", False),
    ("IP-Adresse oder Hostname deines {model}.", False),
    ("Gib die {model}-Adresse ein.", False),
    ("Lade die {model} Display-GUI neu.", False),
    ("Wählt die Funktionen für diese {model}-Installation aus.", False),
])
def test_the_german_article_rule_classifies_samples(sentence: str, wrong: bool) -> None:
    assert bool(WRONG_GERMAN_ARTICLE.search(sentence)) is wrong


def test_german_names_the_station_with_the_masculine_article():
    texts = _leaves(_load("de"))
    assert not {"/".join(path): value for path, value in texts.items() if WRONG_GERMAN_ARTICLE.search(value)}
    assert texts[("options", "error", "camera_quality_unsupported")].startswith("Dieser {model} ")
    assert texts[("exceptions", "text_memo_write_not_supported_c100x", "message")].startswith("Der {model} ")
    device_not_registered = ("issues", "device_user_required", "fix_flow", "error", "device_not_registered")
    assert texts[device_not_registered].startswith("Der {model} ")
