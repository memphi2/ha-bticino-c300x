from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "bticino_c300x"
TRANSLATIONS = INTEGRATION / "translations"


def test_localized_translation_files_match_english_keys() -> None:
    english = _load_json(TRANSLATIONS / "en.json")

    for language in ("de", "it", "fr", "es"):
        localized = _load_json(TRANSLATIONS / f"{language}.json")
        assert _leaf_paths(localized) == _leaf_paths(english)


def test_devices_and_functions_has_one_name_and_the_same_groups_in_every_flow() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        options = data["options"]["step"]
        overview = options["device_activations"]
        for model in ("init", "init_c100x"):
            assert options[model]["menu_options"]["devices"] == options["devices"]["title"]
        assert options["devices"]["menu_options"]["device_activations"] == overview["title"]
        assert data["config"]["step"]["user_device_activations"]["description"] == overview["description"]
        for group in ("station_records", "observed_records", "manual_records"):
            assert "{" + group + "}" in overview["description"]
        for area in ("config", "options"):
            stair = data[area]["step"]["stair_light_settings"]
            assert stair["data"]["device_activation_mode"] == stair["title"]
        if path.stem in ("en", "strings", "de"):
            assert overview["title"] == ("Geräteübersicht" if path.stem == "de" else "Device inventory")
            assert stair["title"] == ("Treppenlicht-Adresse" if path.stem == "de" else "Stair light address")


# Each language has one word for the station ("station", "stazione"); the
# outdoor unit keeps its own ("poste extérieur", "posto esterno").
OTHER_WORDS_FOR_THE_STATION = {
    "de": ("innenstation",),
    "fr": ("platine", "poste intérieur"),
    "it": ("postazione", "posto interno"),
}


def test_each_language_has_one_word_for_the_station() -> None:
    for language, words in OTHER_WORDS_FOR_THE_STATION.items():
        text = (TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8").lower()
        for word in words:
            assert not re.search(rf"\b{word}\b", text), (language, word)


# The words for the stair light that its button does not use.
OTHER_WORDS_FOR_THE_STAIR_LIGHT = {"fr": ("éclairage", "lumière escalier")}


def test_each_language_has_one_word_for_the_stair_light() -> None:
    # The button's word, also for the activation type, the event and the card.
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        word = data["entity"]["button"]["stair_light"]["name"]
        types = data["selector"]["device_activation_item_type"]["options"]
        assert types["stair_light"] == data["entity"]["event"]["stair_light"]["name"] == word, path.name
        # A station item without a name: its type, then its address.
        for kind, label in types.items():
            assert data["entity"]["button"][f"activation_{kind}"]["name"] == f"{label} {{address}}", (path.name, kind)
    card = (INTEGRATION / "frontend" / "c300x-translations.js").read_text(encoding="utf-8").lower()
    for language, words in OTHER_WORDS_FOR_THE_STAIR_LIGHT.items():
        text = (TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8").lower()
        for other in words:
            assert other not in text and other not in card, (language, other)


def test_snapshot_size_help_distinguishes_display_stills_from_video_stills() -> None:
    """A still of the 800x480 display is resized to the size; a still from the
    video (a ring on High, an outdoor unit's camera) is fitted into it."""

    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        for area, step in (
            ("config", "user_visitor_snapshot"), ("options", "visitor_snapshot"),
        ):
            help_texts = data[area]["step"][step]["data_description"]
            height, width = help_texts["snapshot_height"], help_texts["snapshot_width"]
            assert all(size in height for size in ("800×480", "400×240", "5:3")), (path.name, step)
            assert "800×480" in width and "High" in width, (path.name, step)
            # Not every still is taken from the display.
            text = (width + " " + height).lower()
            assert "framebuffer" not in text and "960×576" not in text, (path.name, step)
            assert "688" not in width and "587×480" not in height
        for area in ("config", "options"):
            assert "800×480" in data[area]["error"]["invalid_snapshot_option"], path.name


# Every value the speaker's last_result can take: the agent's endings
# (native_agent/src/announce_device.c) and the ones media_player.py sets itself.
SPEAKER_RESULTS = {
    "played", "preempted", "stopped", "device_busy", "sound_path_failed", "play_failed",
    "failed", "not_played", "unknown",
}


SPEAKER_PREEMPTED = {
    "strings": "Interrupted by a call or camera view",
    "en": "Interrupted by a call or camera view",
    "de": "Von einem Ruf oder der Kameraansicht unterbrochen",
    "fr": "Interrompu par un appel ou l'affichage caméra",
    "it": "Interrotto da una chiamata o dalla vista telecamera",
    "es": "Interrumpido por una llamada o una vista de cámara",
}


def test_the_speaker_shows_its_state_and_last_result_in_words_with_a_state_icon() -> None:
    from custom_components.bticino_c300x.speaker_queue import _RESULT_ERRORS

    assert set(_RESULT_ERRORS) <= SPEAKER_RESULTS
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        speaker = _load_json(path)["entity"]["media_player"]["speaker"]
        assert set(speaker["state"]) == {"idle", "playing"}, path.name
        last_result = speaker["state_attributes"]["last_result"]
        assert last_result["name"]
        assert set(last_result["state"]) == SPEAKER_RESULTS, path.name
        # A door call, an intercom call and the camera view all take the speaker
        # (native_agent/src/announce_frames.c).
        assert last_result["state"]["preempted"] == SPEAKER_PREEMPTED[path.stem], path.name
        assert all(last_result["state"].values())
    icons = _load_json(INTEGRATION / "icons.json")["entity"]["media_player"]["speaker"]
    assert icons == {"default": "mdi:bullhorn-outline", "state": {"playing": "mdi:bullhorn"}}


# Every cause the capture can record for a visitor image that was not taken.
SNAPSHOT_FAILURES = {
    "snapshot_unavailable", "snapshot_throttled", "invalid_snapshot_size", "invalid_image",
    "agent_unreachable", "agent_error", "save_failed",
}


def _snapshot_failure_codes() -> set[str]:
    """Read the causes out of snapshot_capture.py: what ``_failed`` is called
    with and what ``snapshot_failure_cause`` can return."""

    tree = ast.parse((INTEGRATION / "snapshot_capture.py").read_text(encoding="utf-8"))
    sources: list[ast.AST] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_failed"):
            sources.extend(node.args)
        elif isinstance(node, ast.FunctionDef) and node.name == "snapshot_failure_cause":
            # Skip the docstring; every other text in it is a cause.
            sources.extend(node.body[1:])
    return {
        child.value for source in sources for child in ast.walk(source)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    }


def test_the_italian_visitor_image_failures_name_the_agent_as_the_file_does() -> None:
    """The Italian file keeps "device agent"; a second term for it reads as a second thing."""

    states = _load_json(TRANSLATIONS / "it.json")["entity"]["switch"]["stream_snapshots"][
        "state_attributes"]["last_failure"]["state"]
    for code in ("agent_unreachable", "agent_error"):
        assert "device agent" in states[code].lower(), code
        assert "agente del dispositivo" not in states[code].lower(), code


def test_every_visitor_image_failure_is_shown_in_words_in_every_language() -> None:
    """The switch attribute keeps the code; the frontend shows the translated text."""

    assert _snapshot_failure_codes() == SNAPSHOT_FAILURES
    english = _load_json(TRANSLATIONS / "en.json")["entity"]["switch"]["stream_snapshots"]
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        switch = _load_json(path)["entity"]["switch"]["stream_snapshots"]
        last_failure = switch["state_attributes"]["last_failure"]
        assert last_failure["name"], path.name
        assert set(last_failure["state"]) == SNAPSHOT_FAILURES, path.name
        assert all(last_failure["state"].values()), path.name
        if path.stem not in ("strings", "en"):
            # A copied English text is not a translation.
            assert last_failure["name"] != english["state_attributes"]["last_failure"]["name"]
            for code, text in last_failure["state"].items():
                assert text != english["state_attributes"]["last_failure"]["state"][code], (path.name, code)
    guide = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    for code, text in english["state_attributes"]["last_failure"]["state"].items():
        assert f"| `{code}` | {text} |" in guide, code


def test_native_camera_audio_explains_prerequisites_on_all_feature_forms() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        for area, step in (
            ("config", "user_features"), ("options", "audio_levels"),
        ):
            form = data[area]["step"][step]
            assert form["data"]["native_two_way_audio"]
            hint = form["data_description"]["native_two_way_audio"]
            for prerequisite in ("2026.11", "Labs", "WebRTC", "HTTPS"):
                assert prerequisite in hint
            assert "{model}" in hint


def test_display_patch_help_says_that_the_alarmo_settings_are_kept() -> None:
    """With the Display patch off the Alarmo entities stay (alarm commands do
    not need the patch); only weather, pages and tiles are discarded."""

    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        data = json.loads(path.read_text(encoding="utf-8"))
        texts = [
            data["config"]["step"]["user_dashboard"]["data_description"]["device_ui_enabled"],
            data["options"]["step"]["dashboard"]["data_description"]["device_ui_enabled"],
        ]
        actions_word = {"de": "Aktionen", "fr": "actions", "it": "azioni", "es": "acciones"}.get(
            path.stem, "action"
        )
        for text in texts:
            assert "Alarmo" in text, (path.name, text)
            # The display actions are discarded with the patch off as well.
            assert actions_word in text, (path.name, text)


STAY_OPEN_WORDING = {
    "strings": ("Keep the page open on screen standby", "standby", "Alarm"),
    "en": ("Keep the page open on screen standby", "standby", "Alarm"),
    "de": ("Seite im Bildschirm-Standby offen lassen", "Standby", "Alarm-Seite"),
    "fr": ("Garder la page ouverte pendant la veille de l'écran", "veille", "Alarme"),
    "it": ("Tenere aperta la pagina durante lo standby dello schermo", "standby", "Allarme"),
    "es": ("Mantener la página abierta con la pantalla en reposo", "reposo", "Alarma"),
}


def test_stay_open_option_names_the_screen_standby_it_acts_on() -> None:
    """The display pages only read the flag when the screen goes to standby
    (handleScreenOff in HomeAssistant.qml and Alarm.qml); the old wording
    promised a stay "after an action", which the flag never controlled."""

    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        data = _load_json(path)
        label, standby, alarm_page = STAY_OPEN_WORDING[path.stem]
        for area, step in (
            ("config", "user_dashboard"), ("options", "dashboard"),
        ):
            form = data[area]["step"][step]
            assert form["data"]["dashboard_prevent_return"] == label, (path.name, step)
            help_text = form["data_description"]["dashboard_prevent_return"]
            assert standby in help_text, (path.name, step, help_text)
            assert alarm_page in help_text, (path.name, step, help_text)


def test_the_home_page_buttons_name_the_home_page_like_the_rest_of_german() -> None:
    """The German texts call the station's home page "Startseite" everywhere."""

    data = _load_json(TRANSLATIONS / "de.json")
    for area, step in (
        ("config", "user_dashboard"), ("options", "dashboard"),
    ):
        form = data[area]["step"][step]
        for text in (form["data"]["dashboard_dynamic_homepage"],
                     form["data_description"]["dashboard_dynamic_homepage"]):
            assert "Startseite" in text, (step, text)
            assert "Hauptseite" not in text, (step, text)


def test_smartphone_forwarding_select_translates_internal_options() -> None:
    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        translated_states = _path_value(
            _load_json(path),
            "entity",
            "select",
            "smartphone_forwarding_mode",
            "state",
        )
        assert set(translated_states) == {"enabled", "homeassistant", "blocked"}


def test_event_labels_translate_the_attribute_not_the_timestamp_state() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        events = _load_json(path)["entity"]["event"]
        assert "agent_event" not in events
        for key in ("doorbell_event", "ring"):
            assert "state" not in events[key], (path.name, key)
            ring = events[key]["state_attributes"]["event_type"]["state"]["ring"]
            assert ring.strip() and ring != "ring", path.name


def test_no_string_contains_a_url_because_hassfest_refuses_it() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        strings = _strings(_load_json(path))
        assert [key for key, text in strings if "://" in text] == [], path.name


def _strings(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    if isinstance(value, dict):
        return [item for key, child in value.items() for item in _strings(child, f"{prefix}.{key}")]
    return [(prefix, value)] if isinstance(value, str) else []


def test_localized_translation_placeholders_match_base_strings() -> None:
    """Every language uses the placeholders of strings.json, the model included:
    a text reads the same in every language, not more specific in some."""

    base_placeholders = _translation_placeholders(
        _load_json(INTEGRATION / "strings.json")
    )

    for language in ("en", "de", "it", "fr", "es"):
        localized = _translation_placeholders(_load_json(TRANSLATIONS / f"{language}.json"))
        assert localized == base_placeholders, language


def test_fixable_agent_update_repair_uses_ha_issue_fix_flow_schema() -> None:
    """Validate HA can render the agent-update repair flow."""

    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        data = _load_json(path)
        assert "repairs" not in data
        fix_flow = _path_value(
            data,
            "issues",
            "device_agent_update_required",
            "fix_flow",
        )
        assert _path_value(fix_flow, "step", "confirm")["description"]
        ssh_install = _path_value(fix_flow, "step", "ssh_install")
        assert ssh_install["description"]
        assert set(_path_value(ssh_install, "data")) == {
            "bootstrap_ssh_username",
            "bootstrap_ssh_password",
            "bootstrap_ssh_key",
            "bootstrap_ssh_key_passphrase",
        }
        assert _path_value(fix_flow, "error")["ssh_install_failed"]
        assert _path_value(fix_flow, "abort")["entry_not_loaded"]


def test_fixable_callback_url_repair_uses_ha_issue_fix_flow_schema() -> None:
    """Validate HA can render the callback URL repair flow."""

    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        data = _load_json(path)
        fix_flow = _path_value(
            data,
            "issues",
            "unsupported_callback_url",
            "fix_flow",
        )
        configure = _path_value(fix_flow, "step", "configure")
        assert configure["description"]
        assert set(_path_value(configure, "data")) == {"callback_base_url"}
        assert _path_value(fix_flow, "error")["invalid_callback_base_url"]
        assert _path_value(fix_flow, "abort")["entry_not_loaded"]


def test_fixable_core_qml_hook_repair_uses_ha_issue_fix_flow_schema() -> None:
    """Validate HA can render the core QML hook repair flow."""

    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        data = _load_json(path)
        # The same flow, with its own text while an update owes display steps.
        for key in ("device_core_qml_hook_required", "device_display_followup_pending"):
            fix_flow = _path_value(data, "issues", key, "fix_flow")
            assert _path_value(fix_flow, "step", "confirm")["description"]
            assert _path_value(fix_flow, "error")["core_patch_failed"]
            assert _path_value(fix_flow, "error")["core_patch_verify_failed"]
            assert _path_value(fix_flow, "abort")["entry_not_loaded"]
            assert _path_value(fix_flow, "abort")["core_patch_unsupported"]
            assert _path_value(fix_flow, "abort")["display_unsupported"]
        owed = _path_value(data, "issues", "device_display_followup_pending")
        confirm = _path_value(owed, "fix_flow", "step", "confirm")["description"]
        assert owed["title"] and "{entry_title}" in confirm
        assert "{qml_patch_status}" not in confirm


def test_no_issue_has_both_a_description_and_a_fix_flow() -> None:
    """Hassfest takes the two as exclusive: a fixable issue explains itself in its flow."""

    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        issues = _path_value(_load_json(path), "issues")
        both = sorted(key for key, issue in issues.items() if "description" in issue and "fix_flow" in issue)
        assert both == [], f"{path.name}: {both}"


def test_fixable_frontend_card_repair_uses_ha_issue_fix_flow_schema() -> None:
    """Validate HA can render the Lovelace-card repair flow."""

    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        data = _load_json(path)
        assert "description" not in _path_value(
            data,
            "issues",
            "device_user_required",
        )
        fix_flow = _path_value(
            data,
            "issues",
            "frontend_card_setup_hint",
            "fix_flow",
        )
        assert "description" not in _path_value(
            data,
            "issues",
            "frontend_card_setup_hint",
        )
        confirm = _path_value(fix_flow, "step", "confirm")
        assert confirm["description"]
        assert _path_value(confirm, "data")["dashboard_path"]
        assert _path_value(confirm, "data")["view_path"]


def test_fixable_media_setup_repair_uses_ha_issue_fix_flow_schema() -> None:
    """Validate HA can render the guided media setup repair flow."""

    for path in (
        INTEGRATION / "strings.json",
        TRANSLATIONS / "en.json",
        TRANSLATIONS / "de.json",
        TRANSLATIONS / "it.json",
        TRANSLATIONS / "fr.json",
    ):
        data = _load_json(path)
        issue = _path_value(
            data,
            "issues",
            "media_setup_repair_required",
        )
        assert "description" not in issue
        assert "firewall, rtsp" in issue["title"].format(failed_checks="firewall, rtsp", entry_title="C300X 60")
        fix_flow = _path_value(
            data,
            "issues",
            "media_setup_repair_required",
            "fix_flow",
        )
        confirm = _path_value(fix_flow, "step", "confirm")
        assert confirm["title"]
        assert confirm["description"]
        assert _path_value(fix_flow, "error")["media_setup_repair_failed"]
        assert _path_value(fix_flow, "abort")["entry_not_loaded"]


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _path_value(value: dict[str, Any], *path: str) -> dict[str, Any]:
    current: Any = value
    for key in path:
        current = current[key]
    assert isinstance(current, dict)
    return current


def _leaf_paths(value: Any, prefix: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
    if not isinstance(value, dict):
        return {prefix}

    paths: set[tuple[str, ...]] = set()
    for key, child in value.items():
        paths.update(_leaf_paths(child, (*prefix, key)))
    return paths


def _translation_placeholders(
    value: Any,
    prefix: tuple[str, ...] = (),
) -> dict[tuple[str, ...], set[str]]:
    if isinstance(value, str):
        placeholders = set(re.findall(r"{([a-zA-Z0-9_]+)}", value))
        return {prefix: placeholders} if placeholders else {}
    if not isinstance(value, dict):
        return {}

    placeholders: dict[tuple[str, ...], set[str]] = {}
    for key, child in value.items():
        placeholders.update(_translation_placeholders(child, (*prefix, key)))
    return placeholders


def test_every_error_the_shared_flow_helpers_report_has_a_message_in_each_flow() -> None:
    """A form error without a translation shows its raw key to the user.

    The helpers that setup, reconfigure and options share report errors by key.
    The setup and reconfigure forms look the key up under ``config.error``, the
    options forms under ``options.error``, so each key needs both.
    """

    emitted = set()
    for name in (
        "config_flow_input.py", "config_flow_activations.py", "config_flow_dashboard.py",
        "config_flow_dashboard_pages.py", "config_flow_alarm.py", "config_flow_tiles.py",
    ):
        path = INTEGRATION / name
        if not path.exists():
            continue
        emitted |= set(
            re.findall(
                r'(?:errors\[[^\]]+\]\s*=\s*|"base":\s*|errors\.setdefault\([^,]+,\s*)"([a-z_]+)"',
                path.read_text(encoding="utf-8"),
            )
        )
    assert "invalid_action_map" in emitted
    # An error on a field the form does not have is not shown; it is a base error.
    assert "invalid_dashboard_entity_display_overrides" in emitted
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        for area in ("config", "options"):
            missing = emitted - set(data[area]["error"])
            assert not missing, (path.name, area, sorted(missing))


def test_every_reason_the_flows_abort_with_has_a_message() -> None:
    """An abort reason without a translation shows its raw key.

    The setup and reconfigure flows abort with reasons of their own and with
    the default of Home Assistant's unique id check.
    """

    reasons = {"unique_id_mismatch"}
    options_reasons = set()
    for path in INTEGRATION.glob("config_flow*.py"):
        target = options_reasons if path.stem in {
            "config_flow_display_channel", "config_flow_assignments", "config_flow_maintenance",
            "config_flow_panel", "config_flow_panel_tiles",
        } else reasons
        target.update(re.findall(r'async_abort\(\s*reason="([a-z_]+)"', path.read_text(encoding="utf-8")))
    assert {"already_configured", "cannot_connect", "unique_id_mismatch"} <= reasons
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        missing = reasons - set(_load_json(path)["config"]["abort"])
        missing |= options_reasons - set(_load_json(path)["options"]["abort"])
        assert not missing, (path.name, sorted(missing))


def test_the_general_video_and_audio_forms_are_titled_like_their_menu_entries() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        steps = _load_json(path)["options"]["step"]
        for menu, form in (("init", "features"), ("video", "visitor_snapshot"), ("init_c100x", "features"),
                           ("video", "live_connection"), ("audio", "audio_levels")):
            assert steps[form]["title"] == steps[menu]["menu_options"][form], (path.name, form)


def test_options_menu_names_and_explains_every_area() -> None:
    """Each entry of the settings and its submenus has a label and a line."""

    menus = {
        "init": {
            "features", "devices", "video", "audio", "speech_ai",
            "display", "dashboard_alarm", "system_maintenance", "done",
        },
        "display": {
            "display_mode", "ha_dashboard_page", "dashboard", "dashboard_page_list", "dashboard_entity_display",
            "dashboard_alarm", "panel_pages", "display_controls", "init",
        },
        "devices": {"assign_entrance", "stair_light_settings", "manual_functions", "event_filters",
                    "device_activations", "init"},
        "system_maintenance": {"star_key", "advanced_system", "network", "station_access", "remove_agent", "init"},
        "network": {"maintenance_mdns_discovery", "firewall", "system_maintenance"},
        "station_access": {"maintenance_ssh", "maintenance_no_auth", "system_maintenance"},
        "video": {"picture_quality", "visitor_snapshot", "live_connection", "init"},
        "picture_quality": {"video_resolution", "camera_quality", "camera_quality_high", "camera_quality_low", "video"},
        "audio": {"audio_levels", "audio_codec", "init"},
    }
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        steps = _load_json(path)["options"]["step"]
        for step_id, entries in menus.items():
            menu = steps[step_id]
            assert menu["title"] and menu["description"], path.name
            assert set(menu["menu_options"]) == entries, path.name
            assert set(menu["menu_option_descriptions"]) == entries, path.name
            assert all(menu["menu_options"].values()), path.name
            assert all(menu["menu_option_descriptions"].values()), path.name
            # A menu entry leads to a step of the same name; "done" closes the dialog.
            assert entries - {"done"} <= set(steps), path.name


def test_the_page_list_names_every_page_like_its_form_section() -> None:
    """A page has one name: in the list and as the title of its form."""

    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        steps = _load_json(path)["options"]["step"]
        page_list, sections = steps["dashboard_page_list"], steps["dashboard_pages"]["sections"]
        assert page_list["title"] == steps["dashboard_pages"]["title"], path.name
        assert page_list["description"], path.name
        labels = dict(page_list["menu_options"])
        assert labels.pop("page_new") and labels.pop("display"), path.name
        assert steps["display"]["menu_options"]["ha_dashboard_page"] == steps["ha_dashboard_page"]["title"], path.name
        assert labels == {key: section["name"] for key, section in sections.items()}, path.name
        # The texts of the pages are short enough to be read above a form.
        assert len(steps["dashboard_pages"]["description"]) < 320, path.name


def test_tiles_form_labels_and_choices_are_translated_in_every_language() -> None:
    """The tiles form reads its field labels and choices from the selectors."""

    from custom_components.bticino_c300x.config_flow_forms import (
        dashboard_entity_name_display_selector,
        dashboard_entity_secondary_info_selector,
        dashboard_entity_tile_size_selector,
    )
    from custom_components.bticino_c300x.config_flow_tiles import (
        TILE_LABEL_TRANSLATION_KEY,
        TILE_LABELS,
    )

    choices = {
        TILE_LABEL_TRANSLATION_KEY: set(TILE_LABELS),
        **{
            field.config["translation_key"]: set(field.config["options"])
            for field in (
                dashboard_entity_tile_size_selector(),
                dashboard_entity_name_display_selector(),
                dashboard_entity_secondary_info_selector(),
            )
        },
    }
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        selectors = _load_json(path)["selector"]
        for key, options in choices.items():
            translated = selectors[key]["options"]
            assert options <= set(translated), (path.name, key)
            assert all(translated[option].strip() for option in options), (path.name, key)
        labels = selectors[TILE_LABEL_TRANSLATION_KEY]["options"]
        fields = [labels[key] for key in ("width", "height", "name", "secondary")]
        # The labels are the keys of a tile's fields.
        assert len(set(fields)) == len(fields), path.name
    assert _load_json(INTEGRATION / "strings.json")["selector"][
        TILE_LABEL_TRANSLATION_KEY
    ]["options"] == TILE_LABELS


def test_settings_choices_are_translated_in_every_language() -> None:
    from custom_components.bticino_c300x.config_schemas import (
        _device_activation_action_selector,
        _device_activation_mode_selector,
        _device_activation_type_selector,
        hum_filter_selector,
        webrtc_ice_policy_selector,
    )

    for field in (
        _device_activation_action_selector(has_items=True),
        _device_activation_mode_selector(),
        _device_activation_type_selector(),
        hum_filter_selector(),
        webrtc_ice_policy_selector(),
    ):
        key = field.config["translation_key"]
        for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
            translated = _load_json(path)["selector"][key]["options"]
            assert set(field.config["options"]) == set(translated), (path.name, key)
            assert all(text.strip() for text in translated.values()), (path.name, key)


def test_every_settings_field_has_a_help_text() -> None:
    """Each field of the options forms says what it does, in every language."""

    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        steps = _load_json(path)["options"]["step"]
        for step_id, step in steps.items():
            data = step.get("data", {})
            assert set(data) <= set(step.get("data_description", {})), (path.name, step_id)


def test_the_base_strings_and_the_english_translation_have_the_same_keys() -> None:
    """The other languages are compared with en.json; en.json must match the base."""

    def leaves(value: object, prefix: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
        if not isinstance(value, dict):
            return {prefix}
        found: set[tuple[str, ...]] = set()
        for key, child in value.items():
            found |= leaves(child, (*prefix, key))
        return found

    base = leaves(_load_json(INTEGRATION / "strings.json"))
    english = leaves(_load_json(TRANSLATIONS / "en.json"))

    assert sorted(english - base) == []
    assert sorted(base - english) == []


def test_one_error_has_one_wording_in_setup_and_options() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        for key in ("invalid_alarm_entity", "invalid_action_map", "required"):
            assert data["config"]["error"][key] == data["options"]["error"][key], (path.name, key)


def test_the_display_menu_entry_names_only_what_its_form_offers() -> None:
    """The start page buttons are no setting any more; the page navigation is."""

    root = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
    removed = (
        "home page buttons", "Startseiten-Buttons", "boutons d'accueil", "pulsanti della pagina iniziale",
        # The stay-open option acts on the screen standby, not after an action.
        "after an action", "nach einer Aktion", "après une action", "dopo un'azione",
    )
    standby = {"de": "Standby", "fr": "veille", "it": "standby"}
    for name in ("strings.json", "translations/en.json", "translations/de.json", "translations/fr.json", "translations/it.json"):
        options = json.loads((root / name).read_text(encoding="utf-8"))["options"]["step"]
        text = options["display"]["menu_option_descriptions"]["dashboard"]
        assert not any(word in text for word in removed), name
        assert standby.get(Path(name).stem, "standby") in text, name
        assert options["dashboard"]["data"]["dashboard_navigation"].lower() in text.lower(), name


def test_the_display_form_texts_name_only_the_fields_of_its_schema() -> None:
    """A field removed from the form must not keep a label or help text."""

    from custom_components.bticino_c300x.config_flow_dashboard import dashboard_schema

    fields = {str(key) for key in dashboard_schema().schema}
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        data = _load_json(path)
        for area, step_id in (
            ("config", "user_dashboard"), ("options", "dashboard"),
        ):
            step = data[area]["step"][step_id]
            assert set(step["data"]) == fields, (path.name, step_id)
            assert set(step["data_description"]) == fields, (path.name, step_id)


def test_every_raised_service_error_has_a_message_in_every_language() -> None:
    """A key passed to service_validation_error or home_assistant_error must exist under exceptions."""

    raised: set[str] = set()
    for path in INTEGRATION.rglob("*.py"):
        raised |= set(re.findall(
            r'(?:service_validation|home_assistant)_error\(\s*"([a-z0-9_]+)"', path.read_text(encoding="utf-8")))
    assert {"text_memo_write_not_supported", "station_busy"} <= raised
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        exceptions = _load_json(path)["exceptions"]
        assert sorted(key for key in raised if not exceptions.get(key, {}).get("message")) == [], path.name


def test_camera_quality_form_says_which_stream_it_sets_when_the_resolution_is_low() -> None:
    base = Path(__file__).parents[1] / "custom_components" / "bticino_c300x"
    for path in [base / "strings.json", *sorted((base / "translations").glob("*.json"))]:
        texts = json.loads(path.read_text(encoding="utf-8"))
        option = texts["options"]["step"]
        assert "High" in option["camera_quality_high"]["description"], path.name
        assert "Low" in option["camera_quality_low"]["title"], path.name
        assert re.search(r"app", option["camera_quality_low"]["description"], re.IGNORECASE), path.name
        setup = _load_json(path)["config"]["step"]["user_video_quality"]["description"]
        assert re.search(r"app", setup, re.IGNORECASE), path.name
        assert not re.search(r"door[- ]entry", path.read_text(encoding="utf-8"), re.IGNORECASE), path.name


def test_setup_and_options_explain_defaults_in_every_language() -> None:
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        texts = _load_json(path)
        steps = texts["options"]["step"]
        setup = texts["config"]["step"]["user_video_quality"]["description"]
        for stream in ("high", "low"):
            assert f"{{{stream}_factory}} → {{{stream}_saved}} → {{{stream}_recommended}}" in setup
        assert texts["selector"]["display_mode"]["options"]["app"] in (
            steps["display_mode"]["data_description"]["display_mode"]
        )
        assert "Legacy" in texts["selector"]["display_mode"]["options"]["qml"]
        for field in ("doorbell_calls", "live_view"):
            assert "High" in steps["video_resolution"]["data_description"][field]
        for key, value in (("device_activation_stair_light_p", "01"), ("device_activation_stair_light_n", "00")):
            assert value in steps["stair_light_settings"]["data_description"][key]


def test_camera_quality_help_is_brief_and_preserves_reboot_and_runtime_details() -> None:
    reboot_hints = {
        "strings": "restarts the station",
        "en": "restarts the station",
        "de": "starten die Station neu",
        "fr": "redémarre la station",
        "it": "riavvia la stazione",
        "es": "reinicia la estación",
    }
    wait_hints = {
        "strings": "about 1 minute",
        "en": "about 1 minute",
        "de": "etwa 1 Minute",
        "fr": "environ 1 minute",
        "it": "circa 1 minuto",
        "es": "aproximadamente 1 minuto",
    }
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        texts = _load_json(path)
        steps = texts["options"]["step"]
        wait_hint = wait_hints[path.stem]
        assert wait_hint in texts["config"]["step"]["user_video_quality"]["description"], path.name
        assert wait_hint in texts["options"]["error"]["camera_quality_restart_pending"], path.name
        for step_id in ("camera_quality", "camera_quality_high", "camera_quality_low"):
            step = steps[step_id]
            placeholders = ["recommended", "factory", "running"]
            assert re.findall(r"\{([^{}]+)\}", step["description"]) == placeholders, path.name
            assert len(step["description"]) <= 300, path.name
            assert reboot_hints[path.stem] in step["description"], path.name
            assert wait_hint in step["description"], path.name
            expected = {"size", "bitrate_kbps", "fps"}
            if step_id != "camera_quality_low":
                expected.add("use_recommended_snapshot_size")
            assert set(step["data_description"]) == expected, path.name
            for key, text in step["data_description"].items():
                assert len(text) <= (170 if key == "size" else 120), (path.name, key)


def test_camera_quality_size_help_explains_agent_dependent_optional_size() -> None:
    size_hints = {
        "strings": ("firmware", "installed device agent", "Optional", "proportions", "when offered"),
        "en": ("firmware", "installed device agent", "Optional", "proportions", "when offered"),
        "de": ("Firmware", "installiertem Geräte-Agent", "Optionales", "Proportionen", "wenn angeboten"),
        "fr": ("firmware", "agent installé", "option", "proportions", "si proposée"),
        "it": ("firmware", "agente installato", "opzione", "proporzioni", "se disponibile"),
        "es": ("firmware", "agente del dispositivo instalado", "opcional", "proporciones", "cuando se ofrece"),
    }
    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        step = _load_json(path)["options"]["step"]["camera_quality"]
        size = step["data_description"]["size"]
        assert "960x576" in size, path.name
        assert all(hint in size for hint in size_hints[path.stem]), path.name


def test_camera_quality_english_translation_matches_base_strings() -> None:
    base = _load_json(INTEGRATION / "strings.json")["options"]["step"]["camera_quality"]
    english = _load_json(TRANSLATIONS / "en.json")["options"]["step"]["camera_quality"]
    assert base == english


def _is_errors(node: ast.expr) -> bool:
    """Whether ``node`` names an errors dict: ``errors``, ``setting_errors``, ``self._errors``."""
    name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")
    return name.endswith("errors")


def _error_keys(node: ast.expr | None, scope: ast.AST, seen: frozenset[str] = frozenset()) -> set[str]:
    """The error keys ``node`` can be: a literal, both branches of ``a if c else b``,
    or a variable of ``scope`` assigned one of these."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _error_keys(node.body, scope, seen) | _error_keys(node.orelse, scope, seen)
    if not isinstance(node, ast.Name) or node.id in seen:
        return set()
    keys: set[str] = set()
    for assign in ast.walk(scope):
        pairs = []
        if isinstance(assign, ast.Assign):
            for target in assign.targets:
                pairs.append((target, assign.value))
                if isinstance(target, ast.Tuple) and isinstance(assign.value, ast.Tuple):
                    pairs += zip(target.elts, assign.value.elts, strict=False)
        elif isinstance(assign, ast.AnnAssign):
            pairs.append((assign.target, assign.value))
        for target, value in pairs:
            if isinstance(target, ast.Name) and target.id == node.id:
                keys |= _error_keys(value, scope, seen | {node.id})
    return keys


class _FlowErrors(ast.NodeVisitor):
    """The keys a module puts into a form's errors, and whether it reports ``err.reason``.

    Only error contexts count: ``errors[field] = key``, ``errors = {...}`` (also a
    comprehension), ``errors.setdefault(field, key)``, an ``errors=`` argument, the
    dict a ``*_errors`` function returns, and any ``"base": key`` entry. A variable
    counts only through such a context, resolved in the function that holds it.
    """

    def __init__(self, tree: ast.Module) -> None:
        self.scope: ast.AST = tree
        self.keys: set[str] = set()
        self.reason = False
        self.visit(tree)

    def report(self, node: ast.expr | None) -> None:
        self.keys |= _error_keys(node, self.scope)
        self.reason |= isinstance(node, ast.Attribute) and node.attr == "reason"

    def report_dict(self, node: ast.expr | None) -> None:
        if isinstance(node, ast.Dict):
            for value in node.values:
                self.report(value)
        elif isinstance(node, ast.DictComp):
            self.report(node.value)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer, self.scope = self.scope, node
        if node.name.endswith("_errors"):
            for result in ast.walk(node):
                if isinstance(result, ast.Return):
                    self.report_dict(result.value)
        self.generic_visit(node)
        self.scope = outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Subscript) and _is_errors(target.value):
                self.report(node.value)
            elif _is_errors(target):
                self.report_dict(node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if _is_errors(node.target):
            self.report_dict(node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr == "setdefault" and _is_errors(function.value):
            self.report(node.args[1] if len(node.args) > 1 else None)
        if isinstance(function, ast.Attribute) and function.attr == "_show_bootstrap_verify_error" and node.args:
            self.report(node.args[0])
        for keyword in node.keywords:
            if keyword.arg == "errors":
                self.report_dict(keyword.value)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value == "base":
                self.report(value)
        self.generic_visit(node)


def _flow_reported_errors() -> set[str]:
    """Every error key a setup, reconfigure or options form can show."""

    paths = sorted(INTEGRATION.glob("config_flow*.py"))
    # The flows check the callback URL with this module's helper.
    paths.append(INTEGRATION / "callback_url.py")
    flows = [_FlowErrors(ast.parse(path.read_text(encoding="utf-8"))) for path in paths]
    reported = set().union(*(flow.keys for flow in flows))
    # errors["base"] = err.reason reports the reason the device installer raised.
    assert any(flow.reason for flow in flows)
    integration = "\n".join(path.read_text(encoding="utf-8") for path in INTEGRATION.glob("*.py"))
    constants = dict(re.findall(r'^([A-Z][A-Z0-9_]*) = "([a-z0-9_]+)"$', integration, re.MULTILINE))
    installer = (INTEGRATION / "device_installer.py").read_text(encoding="utf-8")
    for key, constant in re.findall(r'C300XDeviceInstallError\((?:"([a-z0-9_]+)"|([A-Z][A-Z0-9_]*))\)', installer):
        reported.add(key or constants[constant])
    return reported


def test_every_flow_error_message_belongs_to_an_error_the_flows_report() -> None:
    """A message for an error no flow reports is dead text that drifts unnoticed.

    Only places where a flow reports an error count: a key that is also, for
    example, a repair issue id must not keep its form message alive.
    """

    reported = _flow_reported_errors()
    strings = json.loads((INTEGRATION / "strings.json").read_text(encoding="utf-8"))
    unused = sorted(
        f"{section}.error.{key}"
        for section in ("config", "options")
        for key in strings[section].get("error", {})
        if key not in reported
    )
    assert unused == []


def test_the_home_page_buttons_name_the_vendor_layout_stock() -> None:
    names = {"en": "Stock view", "de": "Werksansicht", "it": "Vista di fabbrica", "fr": "Vue d'usine"}
    old = ("Like the original", "Wie das Original", "Come l'originale", "Comme l'original")
    for language, name in names.items():
        data = _load_json(TRANSLATIONS / f"{language}.json")
        option = data["selector"]["dashboard_dynamic_homepage"]["options"]["stock"]
        assert option.startswith(f"{name} ("), (language, option)
        for flow, step in (("config", "user_dashboard"), ("options", "dashboard")):
            help_text = data[flow]["step"][step]["data_description"]["dashboard_dynamic_homepage"]
            assert re.search(re.escape(name) + r"\s?:", help_text), (language, step)
            assert not any(text in help_text for text in old), (language, step)
    strings = _load_json(INTEGRATION / "strings.json")
    assert strings["selector"]["dashboard_dynamic_homepage"]["options"]["stock"].startswith("Stock view (")


def test_the_busy_station_message_is_plain_in_every_language() -> None:
    assert _load_json(INTEGRATION / "strings.json")["exceptions"]["station_busy"]["message"] == (
        "The station is busy with a call. Try again after it ends."
    )
    messages = {
        path.stem: _load_json(path)["exceptions"]["station_busy"]["message"]
        for path in TRANSLATIONS.glob("*.json")
    }
    assert set(messages) == {"de", "en", "es", "fr", "it"}
    assert messages["en"] == "The station is busy with a call. Try again after it ends."
    assert len(set(messages.values())) == 5
    for language, message in messages.items():
        # No agent, error code or HTTP wording reaches the user.
        assert not re.search(r"agent|409|station_busy|HTTP", message, re.IGNORECASE), language


_MIGRATION_GUIDE = "docs/migrate-to-3.1.md"
_MIGRATION_PRESERVES = {
    "strings": "These three entities keep their IDs and history.",
    "en": "These three entities keep their IDs and history.",
    "de": "Die Entitäts-IDs und der Verlauf dieser drei Entitäten bleiben erhalten.",
    "es": "Estas tres entidades conservan sus ID y su historial.",
    "fr": "Ces trois entités conservent leurs identifiants et leur historique.",
    "it": "Queste tre entità mantengono i propri ID e la cronologia.",
}
_MIGRATION_CAMERA_LOCATION = {
    "strings": "on the indoor station", "en": "on the indoor station", "de": "bei der Station",
    "es": "en la estación", "fr": "sur la station", "it": "nella stazione",
}


def test_the_outdoor_units_repair_is_a_short_checklist_with_a_migration_guide() -> None:
    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        data = _load_json(path)
        issue = data["issues"]["outdoor_units_breaking_change"]
        text = issue["description"]
        intro, steps = text.split("\n\n", 1)
        camera = data["entity"]["camera"]["doorbell_camera"]["name"].casefold()
        outdoor, _, rest = intro.partition(". ")
        assert camera not in outdoor.casefold(), path.name
        assert any(camera in sentence.casefold() and _MIGRATION_CAMERA_LOCATION[path.stem] in sentence
                   for sentence in rest.split(". ")), path.name
        assert set(re.findall(r"\{(\w+)\}", text)) == {"entry_title"}, path.name
        assert _MIGRATION_PRESERVES[path.stem] in intro, path.name
        assert re.findall(r"(?m)^(\d+)\. ", steps) == ["1", "2", "3"], path.name
        assert len(text.split()) < 100, path.name
        assert not re.search(r"https?://|\]\(", text), path.name
        assert not re.search(r"bticino_c300x_|event_key|lock_id|entry_id", text), path.name
    german = _load_json(TRANSLATIONS / "de.json")["issues"]["outdoor_units_breaking_change"]
    assert german["title"] == "{entry_title}: Klingelereignis und Türöffner jetzt bei der Außenstelle"


def test_the_outdoor_units_repair_names_the_ring_blueprints_that_stop() -> None:
    # Match the selectors actually offered by the packaged ring blueprints.
    blueprints = INTEGRATION / "blueprints" / "automation" / "bticino_c300x"
    ring = []
    for blueprint in sorted(blueprints.glob("*.yaml")):
        inputs = yaml.load(blueprint.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["blueprint"]["input"]
        if "entrance" in inputs:
            assert inputs["station"]["name"] == "Monitor"
            assert inputs["entrance"]["name"] == "Entrance"
            assert inputs["entrance"]["default"] == []
            ring.append(blueprint.name)
    assert ring == ["auto_reply.yaml", "doorbell_call_android.yaml", "doorbell_call_ios.yaml", "doorbell_notification.yaml",
                    "ring_capture.yaml"]
    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        steps = _load_json(path)["issues"]["outdoor_units_breaking_change"]["description"].split("\n\n", 1)[1]
        first = steps.split("\n2. ", 1)[0]
        for name in ("Doorbell notification", "Ring Call Android", "iOS phone alert", "Automatic reply", "Ring capture)"):
            assert name in first, (path.name, name)
        assert "Wyoming" not in first, path.name
        # The input to select, by the name the blueprint gives it.
        assert "Monitor" in first and "Entrance" in first, path.name


def test_the_migration_guide_preserves_concrete_replacements() -> None:
    text = (ROOT / _MIGRATION_GUIDE).read_text(encoding="utf-8")
    normalized = " ".join(text.split())
    mappings = [row.split(" | ", 1) for row in text.splitlines() if row.startswith("| ") and " | " in row]
    for old, new in (
        ("Doorbell state", "Call"),
        ("Device event", "bticino_c300x_agent_event_received"),
        ("bticino_c300x_action_received", "Door"),
        ("BTicino Calendar display reminder", "Monitor"),
        ("BTicino Visitor description announcement", "Monitor"),
        ("BTicino strict phrase decision", "Phrase check"),
        ("BTicino strict phrase decision", "BTicino Ring capture"),
        ("answer_doorbell_call", "answer_call"),
        ("hangup_doorbell_call", "hangup_call"),
        ("evaluate_ring_analysis", "unit that rang"),
        ("unlock_door", "Door unlock"),
        ("unlock_door", "lock_address"),
        ("unlock_door", "lock_name"),
        ("stair_light", "Stair light"),
        ("run_device_activation", "activation's button"),
        ("stop_doorbell_video", "Stop doorbell video"),
        ("reboot", "Reboot"),
        ("reload_gui", "Reload device display"),
        ("delete_latest_video_message", "Delete latest"),
        ("delete_latest_text_memo", "Delete latest"),
        ("delete_latest_voice_memo", "Delete latest"),
        ("Notify with", "led: true"),
    ):
        assert any(old in before and new in after for before, after in mappings), (old, new)
    assert "These three entities keep their IDs and history." in normalized.replace("**", "")
    assert "**Doorbell camera** on the indoor station" in normalized
    assert "will no longer fire" in normalized
    assert "`event_key: doorbell_pressed` with `event_type: doorbell_pressed`" in normalized
    assert "event_data:\n      event_type: doorbell_pressed" in text
    assert "top-level `address` moved to `data.address`" in normalized
    assert "use `button.press`" in normalized
    for key in (
        "event", "event_key", "event_type_key", "event_name", "event_value", "event_label", "event_label_*",
        "video_available", "call_id", "unit", "last_ring_at",
    ):
        assert f"`{key}`" in text, key
    assert "**Station ring** for the earliest trigger" in normalized
    assert "**Light activations were removed**, not converted to **Actuator**" in normalized
    assert "instead of address `10`" in normalized
    assert "old lock and manual stair light buttons" in normalized
    for model in ("classe-300x", "classe-100x"):
        guide = ROOT / "docs" / model / "5-update-and-removal.md"
        assert "](../migrate-to-3.1.md)" in guide.read_text(encoding="utf-8")


# The word for the target, as target_unsupported asks for it, and the old
# word for an entry.
_TARGET_WORDS = {
    "strings": ("target", "entry"), "en": ("target", "entry"), "de": ("Ziel", "Eintrag"),
    "fr": ("cible", "entrée"), "it": ("obiettivo", "voce"), "es": ("destino", "entrada"),
}


def test_an_unknown_target_is_reported_as_a_target() -> None:
    # service_target.py raises it for an entity of another integration, an
    # entity without a device and a device that is gone; none is an entry.
    for path in [INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))]:
        exceptions = _load_json(path)["exceptions"]
        message = exceptions["unknown_entry"]["message"]
        target, entry = _TARGET_WORDS[path.stem]
        assert target in exceptions["target_unsupported"]["message"], path.name
        assert target in message.lower() or target in message, path.name
        assert entry not in message, path.name


def test_french_calls_the_outdoor_unit_poste_exterieur() -> None:
    # "platine" is the station in the French texts since 2.10.0; the outdoor
    # unit must not read almost the same.
    from custom_components.bticino_c300x.capabilities import EVENT_LABELS

    texts = (TRANSLATIONS / "fr.json").read_text(encoding="utf-8")
    for text in (texts, *EVENT_LABELS["fr"].values()):
        assert "platine de rue" not in text.lower() and "platines de rue" not in text.lower()
    assert _load_json(TRANSLATIONS / "fr.json")["device"]["outdoor_unit"]["name"] == "Poste extérieur {unit}"
    assert EVENT_LABELS["fr"]["call_caller_identified"].startswith("Poste extérieur")


def test_italian_names_a_ring_with_one_word() -> None:
    events = _load_json(TRANSLATIONS / "it.json")["entity"]["event"]
    unit = events["doorbell_event"]["state_attributes"]["event_type"]["state"]["ring"]
    station = events["ring"]["state_attributes"]["event_type"]["state"]["ring"]
    assert unit == station == "Suono"
    assert events["ring"]["name"].startswith(station)
    assert "squillo" not in (TRANSLATIONS / "it.json").read_text(encoding="utf-8").lower()


def test_ssh_texts_name_no_root_tool_and_no_old_agent() -> None:
    # Setup texts name no rooting tool and no image building (only that SSH
    # root access is needed), and no text describes agents of old releases.
    forbidden = re.compile(
        r"root tool|Root-Tool|outil root|strumento di root|herramienta de root"
        r"|\bimage\b|\bImage\b|\bimmagine\b|\bimagen\b"
        r"|\b[Aa]gent[e]? (?:\d+\.\d+|von)|2\.9\.0",
    )
    for path in (INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        data = _load_json(path)
        texts = []
        for errors in (data["config"]["error"], data["issues"]["device_agent_update_required"]["fix_flow"]["error"]):
            texts += [errors["ssh_unreachable"], errors["ssh_password_login_disabled"]]
        for text in texts:
            assert not forbidden.search(text), (path.name, text)
        assert "SSH" in texts[0] and "root" in texts[0].casefold(), path.name


def test_every_reason_a_ring_capture_is_refused_with_has_its_own_words_in_every_language() -> None:
    component = TRANSLATIONS.parent
    used = set()
    for source in ("ring_capture.py", "use_cases/ring_capture.py"):
        used |= set(re.findall(r'"(ring_capture_[a-z_]+)"', (component / source).read_text(encoding="utf-8")))
    assert used == {
        "ring_capture_busy", "ring_capture_call_in_use", "ring_capture_no_place", "ring_capture_call_answered",
        "ring_capture_announcement_watched",
    }
    for path in (component / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))):
        exceptions = json.loads(path.read_text(encoding="utf-8"))["exceptions"]
        messages = [exceptions[key]["message"] for key in sorted(used)]
        assert len(set(messages)) == len(used), path.name
        for message in messages:
            assert message.startswith("{model} "), (path.name, message)
            # The old text blamed a video client for every refusal.
            assert not re.search(r"video.client|client.*v[ií]deo|Video-Client", message), (path.name, message)


def test_the_hum_filter_is_named_and_explained_in_every_language() -> None:
    """The field shows on the levels form; its help names both cut-offs and the model."""

    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        step = _load_json(path)["options"]["step"]["audio_levels"]
        assert step["data"]["hum_filter"].strip(), path.name
        help_text = step["data_description"]["hum_filter"]
        assert "150 Hz" in help_text and "500 Hz" in help_text and "Classe 300X" in help_text, path.name
        assert set(_load_json(path)["selector"]["hum_filter"]["options"]) == {"off", "mild", "strong", "learned"}, path.name


def test_texts_that_point_to_the_speech_and_ai_settings_use_its_menu_name() -> None:
    """The menu entry is "Speech and AI"; texts pointing there name it so, not an older entry."""

    sources = {
        path: path.read_text(encoding="utf-8")
        for path in (
            INTEGRATION / "strings.json",
            *TRANSLATIONS.glob("*.json"),
            INTEGRATION / "notify.py",
            INTEGRATION / "notify_speech.py",
            *(ROOT / "blueprints").rglob("*.yaml"),
            *(INTEGRATION / "blueprints").rglob("*.yaml"),
        )
    }
    old_names = re.compile(
        r"under Speech in|AI settings|unter Sprachausgabe in|KI-Einstellungen|en Voz en los|ajustes de IA"
        r"|sous Synthèse vocale dans|paramètres IA|in Sintesi vocale nelle|impostazioni IA"
    )
    assert {path.name: old_names.findall(text) for path, text in sources.items() if old_names.search(text)} == {}
    for language in ("de", "en", "es", "fr", "it"):
        data = _load_json(TRANSLATIONS / f"{language}.json")
        menu = data["options"]["step"]["speech_ai"]["title"]
        assert menu in data["exceptions"]["reply_speech_unavailable"]["message"]
        assert menu in data["services"]["evaluate_ring_analysis"]["description"]


def test_texts_name_only_the_supported_qt4_firmware() -> None:
    """The Classe 300X with the Qt 4 display is supported on 1.7.19 and 2.0.2, not a whole 1.7 or 2.0 line."""

    for path in (INTEGRATION / "strings.json", *TRANSLATIONS.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        assert not re.findall(r"\b(?:1\.7|2\.0)\.x\b", text), path.name
        assert "1.7.19" in _load_json(path)["config"]["step"]["bootstrap_install"]["data_description"]["bootstrap_ssh_key"]


def test_placeholders_are_names_as_hassfest_requires():
    """hassfest refuses any {...} in a translation that is not a placeholder name."""

    files = [INTEGRATION / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))]
    invalid = []

    def walk(value, path, name):
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}", name)
        elif isinstance(value, str):
            invalid.extend((name, path, found) for found in re.findall(r"\{([^{}]*)\}", value)
                           if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", found))

    for file in files:
        walk(json.loads(file.read_text(encoding="utf-8")), "", file.name)
    assert not invalid
