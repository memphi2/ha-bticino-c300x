from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_services_yaml_has_no_services_the_buttons_replace() -> None:
    sections = _services_yaml_sections()

    for removed in (
        "start_ssh", "reboot", "reload_gui", "stair_light", "unlock_door", "stop_doorbell_video",
        "run_device_activation", "delete_latest_video_message", "delete_latest_text_memo",
        "delete_latest_voice_memo", "answer_doorbell_call", "hangup_doorbell_call",
    ):
        assert removed not in sections


def test_services_target_devices_or_entities_instead_of_entry_ids() -> None:
    sections = _services_yaml_sections()

    assert "entry_id" not in "".join(sections.values())
    for name, text in sections.items():
        if name == "unlock_call":
            action = yaml.safe_load(text)[name]
            assert "target" not in action
            fields = action["fields"]
            assert {key for key, field in fields.items() if field["required"]} == {"entity_id", "unit", "call_id"}
            assert fields["entity_id"]["selector"]["entity"]["filter"] == [{"integration": "bticino_c300x", "domain": "button"}]
        else:
            # hassfest refuses filters on a target's device; the entity filter also offers the devices.
            assert "\n  target:\n    entity:\n      integration: bticino_c300x\n" in text, name
            assert "\n    device:\n" not in text, name


def test_services_yaml_exposes_doorbell_video_activation() -> None:
    sections = _services_yaml_sections()

    assert "activate_doorbell_video" in sections
    assert "answer_call" in sections
    assert "hangup_call" in sections
    assert "capture_doorbell_call" in sections
    assert "\n    audio:\n" in sections["activate_doorbell_video"]
    assert "\n    call_id:\n" in sections["answer_call"]
    assert "\n    call_id:\n" in sections["hangup_call"]
    assert "/media/c300x/" in _texts("capture_doorbell_call")
    assert "\n    output_path:\n" in sections["capture_doorbell_call"]
    assert "\n    duration_seconds:\n" in sections["capture_doorbell_call"]
    assert "\n    include_audio:\n" in sections["capture_doorbell_call"]
    assert "\n    wav_output_dir:\n" in sections["capture_doorbell_call"]
    assert "\n    announcement_path:\n" in sections["capture_doorbell_call"]
    # The response of a ring recording names what was said, once a speech-to-text entity is chosen.
    assert "transcript" in _strings()["capture_doorbell_call"]["description"]
    # The Wyoming action is gone: the transcription is built in.
    assert "run_ring_wyoming_analysis" not in sections
    assert "run_ring_wyoming_analysis" not in _strings()
    assert "wyoming" not in "".join(sections.values()).lower()
    assert "evaluate_ring_analysis" in sections
    decision = yaml.safe_load(sections["evaluate_ring_analysis"])["evaluate_ring_analysis"]["fields"]
    assert list(decision) == ["expected_phrase", "capture_path", "decision_path", "unlock_on_match"]
    assert {key for key, field in decision.items() if field["required"]} == {"expected_phrase"}
    assert list(_strings()["evaluate_ring_analysis"]["fields"]) == list(decision)
    assert "/config/c300x/latest.capture.json" in _texts("evaluate_ring_analysis")
    assert "result.json" not in _texts("evaluate_ring_analysis")
    assert "\n    unlock_on_match:\n" in sections["evaluate_ring_analysis"]
    assert "\n    lock_id:\n" not in sections["evaluate_ring_analysis"]
    # It opens the unit the recording names; a target of another unit is refused.
    unlock = _strings()["evaluate_ring_analysis"]["fields"]["unlock_on_match"]["description"]
    assert "the outdoor unit that rang in the recording" in unlock
    assert "a target of another outdoor unit is refused" in unlock
    assert "otherwise the unit of the current call" not in unlock
    assert "/config/c300x/analysis/decision.json" in _texts("evaluate_ring_analysis")


def test_services_yaml_exposes_home_call_controls() -> None:
    sections = _services_yaml_sections()

    assert "start_home_call" in sections
    assert "stop_home_call" in sections
    assert "\n    duration_seconds:\n" in sections["start_home_call"]


def test_services_yaml_exposes_latest_video_message_play() -> None:
    sections = _services_yaml_sections()

    assert "play_latest_video_message" in sections
    assert "play_latest_voice_memo" in sections
    assert "media_player_entity_id" in sections["play_latest_video_message"]
    assert "domain: media_player" in sections["play_latest_video_message"]
    assert "media_player_entity_id" in sections["play_latest_voice_memo"]
    assert "domain: media_player" in sections["play_latest_voice_memo"]


def test_services_yaml_exposes_text_memo_writer() -> None:
    sections = _services_yaml_sections()

    assert "write_text_memo" in sections
    assert "\n    text:\n" in sections["write_text_memo"]
    assert "multiline: true" in sections["write_text_memo"]


def _services_yaml_sections() -> dict[str, str]:
    text = (ROOT / "custom_components" / "bticino_c300x" / "services.yaml").read_text(
        encoding="utf-8"
    )
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines(keepends=True):
        if line and not line.startswith(" ") and line.rstrip().endswith(":"):
            current = line.rstrip()[:-1]
            sections[current] = [line]
            continue
        if current is not None:
            sections[current].append(line)

    return {key: "".join(lines) for key, lines in sections.items()}


COMPONENT = ROOT / "custom_components" / "bticino_c300x"
TEXT_FILES = (COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json")))


def _strings(path: Path = TEXT_FILES[0]) -> dict:
    import json

    return json.loads(path.read_text(encoding="utf-8"))["services"]


def _texts(service: str) -> str:
    import json

    return json.dumps(_strings()[service], ensure_ascii=False)


def _texts_of(value: object) -> list[str]:
    if isinstance(value, dict):
        return [text for child in value.values() for text in _texts_of(child)]
    return [value] if isinstance(value, str) else []


def test_service_texts_fit_both_station_models() -> None:
    """Actions are global: their names and descriptions name no station model."""

    for path in TEXT_FILES:
        shown = _texts_of(_strings(path))
        assert [text for text in shown if "C300X" in text or "C100X" in text] == [], path.name


def test_every_action_is_named_and_described_in_every_language() -> None:
    """services.yaml holds the schema; every text is in strings.json and translated."""

    actions = yaml.safe_load((COMPONENT / "services.yaml").read_text(encoding="utf-8"))
    assert len(actions) == 18
    for name, action in actions.items():
        assert not {"name", "description"} & set(action), name
        for field, schema in (action.get("fields") or {}).items():
            assert not {"name", "description"} & set(schema), (name, field)
    explained = {
        name: {field for field, shown in texts.get("fields", {}).items() if "description" in shown}
        for name, texts in _strings().items()
    }
    for path in TEXT_FILES:
        texts = _strings(path)
        assert list(texts) == list(actions), path.name
        for name, action in actions.items():
            assert texts[name]["name"].strip() and texts[name]["description"].strip(), (path.name, name)
            fields = texts[name].get("fields", {})
            assert set(fields) == set(action.get("fields") or {}), (path.name, name)
            assert all(text.strip() for text in _texts_of(fields)), (path.name, name)
            assert all("name" in shown for shown in fields.values()), (path.name, name)
            # The same fields are explained in every language.
            assert {field for field, shown in fields.items() if "description" in shown} == explained[name], (
                path.name, name)
        # hassfest refuses HTML and unknown placeholders in a text.
        assert [text for text in _texts_of(texts) if "<" in text or "{" in text] == [], path.name


def test_reply_to_call_is_described_as_what_it_does_to_the_call() -> None:
    import json

    sections = _services_yaml_sections()
    section = sections["reply_to_call"]
    for field in ("call_id", "message", "tts_engine", "language"):
        assert f"\n    {field}:\n" in section
    # Only the sentence is required; the target is one of the integration's entities.
    assert section.count("required: true") == 1
    assert "integration: bticino_c300x" in section
    for path in TEXT_FILES:
        texts = _strings(path)["reply_to_call"]
        assert "200" in texts["fields"]["message"]["description"], path.name
        errors = json.loads(path.read_text(encoding="utf-8"))["exceptions"]
        for key in ("reply_call_not_ringing", "call_reply_busy", "reply_media_not_ready",
                    "reply_speech_unavailable", "reply_language_unsupported", "reply_codec_unavailable",
                    "reply_talkback_not_ready", "reply_not_played"):
            assert errors[key]["message"].strip(), (path.name, key)
        assert "{language}" in errors["reply_language_unsupported"]["message"], path.name
        assert "{codec}" in errors["reply_codec_unavailable"]["message"], path.name
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons["services"]["reply_to_call"]["service"].startswith("mdi:")


def test_service_icons_name_only_services_that_exist() -> None:
    import json

    icons = json.loads((ROOT / "custom_components/bticino_c300x/icons.json").read_text(encoding="utf-8"))
    assert set(icons.get("services", {})) <= set(_services_yaml_sections())


def test_user_docs_name_no_removed_service() -> None:
    # The CHANGELOG, release notes and developer notes name them on purpose.
    removed = (
        "stop_doorbell_video", "run_device_activation", "unlock_door", "reload_gui",
        "bticino_c300x.stair_light", "bticino_c300x.reboot", "delete_latest_video_message",
        "delete_latest_text_memo", "delete_latest_voice_memo", "answer_doorbell_call",
        "hangup_doorbell_call",
    )
    pages = [ROOT / "README.md", ROOT / "SECURITY.md", ROOT / "PRIVACY.md", *sorted((ROOT / "docs").glob("*.md"))]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        if page.name == "migrate-to-3.1.md":
            # The Before column names the removed actions so users can find their replacements.
            current = []
            mapping = False
            for line in text.splitlines():
                if not line.startswith("|"):
                    mapping = False
                elif line == "| Before | In 3.1 |":
                    mapping = True
                elif mapping:
                    line = line.split("|", 2)[-1]
                current.append(line)
            text = "\n".join(current)
        assert [name for name in removed if name in text] == [], page.name
