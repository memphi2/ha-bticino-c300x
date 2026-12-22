from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_repo  # noqa: E402


def test_repository_has_no_private_hosts_or_token_literals() -> None:
    assert check_repo.check_forbidden_text_patterns() == []


def test_only_local_browser_dependency_tree_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    browser_modules = tmp_path / "tests/browser/node_modules/example/dist"
    browser_modules.mkdir(parents=True)
    assert check_repo.check_forbidden_generated_paths() == []
    runtime_modules = tmp_path / "custom_components/bticino_c300x/node_modules"
    runtime_modules.mkdir(parents=True)
    assert check_repo.check_forbidden_generated_paths() == [
        "forbidden foreign/runtime directory present: custom_components/bticino_c300x/node_modules"
    ]


def test_marketplace_link_exception_does_not_allow_other_owner_text(
    tmp_path, monkeypatch,
) -> None:  # noqa: ANN001
    readme = tmp_path / "README.md"
    readme.write_text(check_repo.PUBLIC_REPOSITORY_URLS[-1], encoding="utf-8")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    assert check_repo.check_forbidden_text_patterns() == []

    with readme.open("a", encoding="utf-8") as stream:
        stream.write("\nowner: " + "mem" + "phi2\n")
    assert check_repo.check_forbidden_text_patterns() == [
        "possible secret/internal value (personal_owner) in README.md"
    ]


def test_sister_project_link_is_allowed(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    readme = tmp_path / "README.md"
    readme.write_text(
        "Use [ha-bticino-c3x2](https://github.com/" + "mem" + "phi2/ha-bticino-c3x2).\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    assert check_repo.check_forbidden_text_patterns() == []


def test_lab_material_is_refused(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    # Any text file counts, also one without a suffix or with an unusual one.
    for name in ("docs.md", "Makefile", "page.mjs", "fix.patch"):
        notes = tmp_path / name
        for text, extra in (("see ../bticino" + "-lab/work", []),
                            ("read ../c300x-fw" + "patch/work", []),
                            ("copy from ../bticino-c300x-usb" + "-root", []),
                            ("run ../bticino-c100x-firmware" + "-tools/unpack", []),
                            ("host c300x.fri" + "tz.box", [f"possible secret/internal value (denied_word) in {name}"])):
            notes.write_text(text + "\n", encoding="utf-8")
            assert check_repo.check_forbidden_text_patterns() == [
                f"possible secret/internal value (lab_material) in {name}", *extra
            ]
        notes.unlink()
    # Naming the public projects is fine; only a checkout next to this one is lab material.
    (tmp_path / "notes.md").write_text("see daniel-sc/bticino-c100x-firmware" + "-tools\n", encoding="utf-8")
    assert check_repo.check_forbidden_text_patterns() == []
    (tmp_path / "notes.md").unlink()
    (tmp_path / "image.bin").write_bytes(b"\0\1bticino" + b"-lab")
    assert check_repo.check_forbidden_text_patterns() == []


def test_station_and_router_names_are_refused(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import hashlib

    # The seed words are only ever stored as hashes, also in this test.
    seeds = ("kel" + "ler", "die" + "le", "fri" + "tz", "fri" + "tz" + "box",
             "haus" + "tür", "garten" + "tor", "garagen" + "tor")
    assert {hashlib.sha256(word.encode()).hexdigest() for word in seeds} == check_repo.DENIED_WORD_HASHES
    notes = tmp_path / "notes.md"
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    for text in (
        "station in the " + "Kel" + "ler",
        "the " + "DIE" + "LE station",
        "router " + "fri" + "tz" + "box" + "7590",
        "host_" + "fri" + "tz" + "_box",
        '"lock_name": "' + "Haus" + 'tür"',
        "the " + "Garten" + "tor lock",
        "# " + "GARAGEN" + "TOR",
    ):
        notes.write_text(text + "\n", encoding="utf-8")
        findings = check_repo.check_forbidden_text_patterns()
        assert "possible secret/internal value (denied_word) in notes.md" in findings
        assert all(seeds[0] not in finding.lower() for finding in findings)
    # Longer words that only contain a seed word stay allowed.
    notes.write_text("the " + "kel" + "lerraum and " + "fri" + "tzi\n", encoding="utf-8")
    assert check_repo.check_forbidden_text_patterns() == []


def test_analysis_narrative_is_refused(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    notes = tmp_path / "notes.md"
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    for text in (
        "we disas" + "sembled the program",
        "opened it in Ghi" + "dra",
        "reverse-engi" + "neered",
        "ran it under str" + "ace",
        "the ltr" + "ace output",
        "unpacked with bin" + "walk",
        "a hex" + "dump of the file",
        "attached gd" + "b to it",
        "a string sea" + "rch found it",
        "searched the program for stri" + "ngs",
    ):
        notes.write_text(text + "\n", encoding="utf-8")
        assert check_repo.check_forbidden_text_patterns() == [
            "possible secret/internal value (analysis_narrative) in notes.md"
        ]
    # Ordinary words that only contain the short names stay allowed.
    for text in ("the gdbus helper", "a trace of the call", "search for strings inside a program"):
        notes.write_text(text + "\n", encoding="utf-8")
        assert check_repo.check_forbidden_text_patterns() == []


def test_new_commits_carry_only_noreply_addresses(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import subprocess

    def commit(email: str) -> None:
        env = {"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": "a",
               "GIT_COMMITTER_EMAIL": email, "PATH": __import__("os").environ["PATH"]}
        subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", "x"], env=env, check=True)

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    commit("1+someone@users.noreply.github.com")
    subprocess.run(["git", "-C", str(tmp_path), "branch", "base"], check=True)
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    commit("2+someone@users.noreply.github.com")
    commit("noreply@github.com")
    commit("49699333+dependabot[bot]@users.noreply.github.com")
    assert check_repo.check_commit_identities("base") == []
    commit("someone@" + "example.org")
    findings = check_repo.check_commit_identities("base")
    assert len(findings) == 1 and "not a GitHub noreply address" in findings[0]
    assert "example.org" not in findings[0]


def test_new_commit_messages_tell_no_analysis_narrative(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import os
    import subprocess

    def commit(message: str) -> None:
        email = "1+someone@users.noreply.github.com"
        env = {"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": "a",
               "GIT_COMMITTER_EMAIL": email, "PATH": os.environ["PATH"]}
        subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", message],
                       env=env, check=True)

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    commit("Older work\n\nwe disas" + "sembled the program")
    subprocess.run(["git", "-C", str(tmp_path), "branch", "base"], check=True)
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    commit("Add a page\n\nShows the energy readout.")
    # Commits already on the base branch are not reported again.
    assert check_repo.check_commit_messages("base") == []
    commit("Fix the ringer\n\nFound it after we decom" + "piled the program.")
    findings = check_repo.check_commit_messages("base")
    assert len(findings) == 1 and "(analysis_narrative)" in findings[0]
    assert "piled" not in findings[0]
    # Without the base branch nothing could be checked, so the check fails instead of passing.
    assert check_repo.check_commit_messages("no-such-base") == [check_repo.missing_base("no-such-base")]
    assert check_repo.check_commit_identities("no-such-base") == [check_repo.missing_base("no-such-base")]


def test_a_name_removed_again_is_still_found_in_the_history(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import os
    import subprocess

    email = "1+someone@users.noreply.github.com"
    env = {"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": "a",
           "GIT_COMMITTER_EMAIL": email, "PATH": os.environ["PATH"]}

    def commit(text: str, message: str = "Change the test") -> None:
        (tmp_path / "test_x.py").write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", message], env=env, check=True)

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    commit("station = 'door'\n")
    subprocess.run(["git", "-C", str(tmp_path), "branch", "base"], check=True)
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    commit("station = '" + "kel" + "ler'\n")
    commit("station = 'door'\n")
    commit("station = 'door'  # changed\n", "Rename the " + "Garten" + "tor example")
    commit("FIRMWARE = ROOT.parent / '../bticino" + "-lab/work'\n")
    commit("station = 'door'\n")
    assert (tmp_path / "test_x.py").read_text(encoding="utf-8").count("door") == 1
    findings = check_repo.check_commit_messages("base")
    assert len(findings) == 3
    assert "adds lab material or a private path or address (lab_material)" in findings[0]
    assert "adds a station, door or router name (denied_word)" in findings[2]
    assert "message names a station, door or router (denied_word)" in findings[1]
    assert all(("kel" + "ler") not in finding.lower() and ("garten" + "tor") not in finding.lower()
               for finding in findings)


def test_the_hooks_refuse_a_name_before_it_is_committed(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import subprocess

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    test = tmp_path / "test_x.py"
    test.write_text("lock = 'Hoftor'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert check_repo.hook(["--staged"]) == 0
    test.write_text("lock = '" + "Garagen" + "tor'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert check_repo.hook(["--staged"]) == 1
    message = tmp_path / "MSG"
    message.write_text("Add a lock\n\n# Lines starting with # are left out: " + "kel" + "ler\n", encoding="utf-8")
    assert check_repo.hook(["--message", str(message)]) == 0
    message.write_text("Name the " + "Haus" + "tür lock\n", encoding="utf-8")
    assert check_repo.hook(["--message", str(message)]) == 1
    root = Path(__file__).resolve().parents[1]
    for name, argument in (("pre-commit", "--staged"), ("commit-msg", '--message "$1"')):
        hook = root / "scripts" / "hooks" / name
        assert hook.stat().st_mode & 0o111
        assert f"scripts/check_repo.py\" {argument}" in hook.read_text(encoding="utf-8")


def test_the_hooks_accept_what_the_repository_check_accepts(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    import subprocess

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q", "-b", "main"], check=True)
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    readme = tmp_path / "README.md"
    readme.write_text(f"See the [releases]({check_repo.PUBLIC_REPOSITORY_URLS[0]}/releases).\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert check_repo.check_forbidden_text_patterns() == []
    assert check_repo.hook(["--staged"]) == 0
    # git commit -v appends the diff, removed lines included, below a scissors line.
    message = tmp_path / "MSG"
    message.write_text("Remove a stray file\n# ------------------------ >8 ------------------------\n"
                       "-station = '" + "kel" + "ler'\n", encoding="utf-8")
    assert check_repo.hook(["--message", str(message)]) == 0


def test_forbidden_text_findings_do_not_echo_matched_value(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    matched_value = "do-not-log-this-value"
    test_file = tmp_path / "config.yaml"
    test_file.write_text("pass" + f"word: '{matched_value}'\n", encoding="utf-8")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    findings = check_repo.check_forbidden_text_patterns()

    assert findings == [
        "possible secret/internal value (password_assignment) in config.yaml"
    ]
    assert matched_value not in findings[0]


def test_repository_security_and_privacy_docs_cover_required_topics() -> None:
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    privacy = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    legal = (ROOT / "docs" / "legal.md").read_text(encoding="utf-8")

    assert "Token Handling" in security
    assert "Maintenance Surface" in security
    assert "private hosts" in security
    assert "Local Data Flow" in privacy
    assert "Diagnostics" in privacy
    assert "callback URLs" in privacy
    assert "No firmware or APK payloads" in legal
    assert "No vendored third-party controller code" in legal
    assert "Trademark notice" in legal
    assert "Apache License, Version 2.0" in legal
    assert (ROOT / "NOTICE").exists()


def test_privacy_discloses_optional_speech_to_text_audio_and_transcript_files() -> None:
    privacy = " ".join((ROOT / "PRIVACY.md").read_text().lower().split())
    for topic in ("speech-to-text entity", "recorded audio", "answering-machine video message", "cloud service",
                  "nothing is sent without a chosen entity", "transcript", "visitor history",
                  "voicemail sensor", "expected phrase", "decision.json"):
        assert topic in privacy, topic
    assert "wyoming" not in privacy.split("### transcription", 1)[1].split("## ", 1)[0]
    reception = privacy.split("### visitor reception", 1)[1].split("### ", 1)[0]
    assert "wyoming" in reception and "does not save" in reception


def test_manifest_identifies_public_maintainer_without_private_metadata() -> None:
    manifest = json.loads(
        (ROOT / "custom_components/bticino_c300x/manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert manifest["codeowners"] == ["@mem" + "phi2"]
    assert "bticino-c300x" in manifest["documentation"]
    assert "bticino-c300x" in manifest["issue_tracker"]


def test_public_maintainer_handle_does_not_allow_private_owner_values(tmp_path, monkeypatch):
    path = tmp_path / "README.md"
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    handle = "@mem" + "phi2"
    path.write_text(handle, encoding="utf-8")
    assert check_repo.check_forbidden_text_patterns() == []
    for value in (handle[1:], handle + "-private", "@" + handle):
        path.write_text(value, encoding="utf-8")
        assert check_repo.check_forbidden_text_patterns() == [
            "possible secret/internal value (personal_owner) in README.md"
        ]


def test_config_entry_typing_checks_import_symbols_not_name_prefixes(tmp_path, monkeypatch):
    component = tmp_path / "custom_components/bticino_c300x"
    component.mkdir(parents=True)
    (component / "entry_types.py").write_text(
        "# type BticinoC300XConfigEntry = ConfigEntry[BticinoC300XRuntimeData]\n"
        "# BticinoC300XConfigEntry = Any\n", encoding="utf-8"
    )
    module = component / "example.py"
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    module.write_text(
        "from homeassistant.config_entries import ConfigEntryState\n"
        "state = config_entries.ConfigEntryState.LOADED\n"
        "example_text = 'config_entries.ConfigEntry'\n"
        "def example(state: 'config_entries.ConfigEntryState'): pass\n", encoding="utf-8"
    )
    assert check_repo.check_config_entry_typing() == []
    for source in (
        "from homeassistant.config_entries import (ConfigEntryState, ConfigEntry as Entry)\n",
        "entry = config_entries.ConfigEntry\n",
        "def example(entry: 'config_entries.ConfigEntry'): pass\n",
        "def example() -> 'config_entries.ConfigEntry': pass\n",
        "entries: list['config_entries.ConfigEntry']\n",
        "type Entry = 'config_entries.ConfigEntry'\n",
        '''def example(entry: "list['config_entries.ConfigEntry']"): pass\n''',
    ):
        module.write_text(source, encoding="utf-8")
        assert len(check_repo.check_config_entry_typing()) == 1


def test_manifest_loads_required_webhook_dependency() -> None:
    manifest = json.loads(
        (ROOT / "custom_components/bticino_c300x/manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert "webhook" in manifest["dependencies"]
    assert "webhook" not in manifest.get("after_dependencies", [])


def test_manifest_loads_required_go2rtc_dependency() -> None:
    manifest = json.loads(
        (ROOT / "custom_components/bticino_c300x/manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert "go2rtc" in manifest["dependencies"]
    assert "go2rtc" not in manifest.get("after_dependencies", [])


def test_privacy_names_the_call_times_in_diagnostics():
    """Diagnostics carry the media timeline; the privacy text must say so with its real size."""
    from custom_components.bticino_c300x.media_timeline import (
        MAX_MEDIA_TIMELINE_ENTRIES,
    )

    privacy = " ".join((ROOT / "PRIVACY.md").read_text(encoding="utf-8").split())
    assert f"the times of the last {MAX_MEDIA_TIMELINE_ENTRIES} call and video events" in privacy


def test_privacy_names_what_the_smart_home_panel_shows_to_anyone_at_the_monitor():
    """Each kind of data the panel puts on the wall display is disclosed."""

    text = " ".join((Path(__file__).resolve().parents[1] / "PRIVACY.md").read_text(encoding="utf-8").split())
    for phrase in (
        "Anyone at the monitor can see what the panel shows",
        "current location to anyone at the monitor",
        "names and readings of the devices in the Home Assistant Energy dashboard",
        "bticino_c300x.panel_message",
        "visitor photos and recordings",
        "door release buttons, garage doors",
        "opens the station's microphone for Assist after a tap",
        "sends the station's microphone to that entrance",
        "any device in your local network can play the door camera's video and sound",
    ):
        assert phrase in text, phrase


def test_public_link_exception_covers_only_the_exact_repository(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    owner = "https://github.com/" + "mem" + "phi2/"
    allowed = [
        f"{owner}ha-bticino-c3x2",
        f"{owner}ha-bticino-c3x2/releases",
        f"({owner}ha-bticino-c300x#readme)",
    ]
    for text in allowed:
        assert check_repo.broken_text_rules(text) == [], text
    for text in (f"{owner}ha-bticino-c3x2-lab", f"{owner}ha-bticino-c3x2lab", f"{owner}ha-bticino-c300x-lab"):
        assert "personal_owner" in check_repo.broken_text_rules(text), text


def test_device_hardware_addresses_are_refused(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    notes = tmp_path / "notes.md"
    # Split, so this file itself holds no address the rule refuses.
    for text in ("wlan0 is 00:1a:2b" + ":3c:4d:5e", "usb0 is 00-1A-2B" + "-3C-4D-5E.", "station c300x-001a2b" + "3c4d5e"):
        notes.write_text(text + "\n", encoding="utf-8")
        assert check_repo.check_forbidden_text_patterns() == [
            "possible secret/internal value (hardware_address) in notes.md"
        ], text
    # The firmware's shared usb0 address, documentation, local, group and counting placeholders.
    notes.write_text(
        "00:03:50:81:02:10 c300x-000350810210 00:00:5e:00:53:01 02:11:22:33:44:55 "
        "aa:bb:cc:dd:ee:ff 01:00:5e:00:00:fb 00:11:22:33:44:55 c300x-000000000001 12:34:56\n",
        encoding="utf-8",
    )
    assert check_repo.check_forbidden_text_patterns() == []


def test_public_ipv4_addresses_are_refused(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    notes = tmp_path / "notes.md"
    for text in ("router at 81.10" + ".20.30, then", "The router is 81.10" + ".20.30."):
        notes.write_text(text + "\n", encoding="utf-8")
        assert check_repo.check_forbidden_text_patterns() == ["possible secret/internal value (public_ipv4) in notes.md"]
    notes.write_text(
        "127.0.0.1 0.0.0.0 192.0.2.10 198.51.100.1 203.0.113.5 239.255.76.67 224.0.0.251 "
        "169.254.1.1 1.2.3.4 OID 1.3.6.1.5.5.7.3.1 version 1.7.19\n",
        encoding="utf-8",
    )
    assert check_repo.check_forbidden_text_patterns() == []


def test_pictures_carry_no_metadata(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from PIL import Image, PngImagePlugin

    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    picture = Image.new("RGB", (4, 4))
    picture.save(tmp_path / "clean.png")
    picture.save(tmp_path / "clean.webp", icc_profile=b"profile")
    assert check_repo.check_image_metadata() == []
    text = PngImagePlugin.PngInfo()
    text.add_text("Author", "someone")
    picture.save(tmp_path / "text.png", pnginfo=text)
    exif = Image.Exif()
    exif[0x010F] = "camera"
    picture.save(tmp_path / "exif.webp", exif=exif)
    assert sorted(check_repo.check_image_metadata()) == [
        "picture metadata (EXIF) in exif.webp",
        "picture metadata (tEXt) in text.png",
    ]


def test_privacy_names_the_map_tile_server_and_cache_of_the_code():
    """The online map section says what panel_map_tiles.py really requests and keeps."""

    import re

    root = Path(__file__).resolve().parents[1]
    code = (root / "custom_components/bticino_c300x/panel_map_tiles.py").read_text(encoding="utf-8")
    text = " ".join((root / "PRIVACY.md").read_text(encoding="utf-8").split())
    hosts = set(re.findall(r"https://([\w.-]+)/", code))
    assert hosts == {"tile.openstreetmap.org"}
    tiles, mebibytes = re.search(r"len\(self\.entries\) > (\d+) or self\.size > (\d+) \* 1024 \* 1024", code).groups()
    assert re.search(r'_AGENT = f"BTicino-C300X-Panel/\{_VERSION\}"', code)
    for phrase in (
        "`tile.openstreetmap.org` over HTTPS",
        f"up to {tiles} tiles ({mebibytes} MiB) in memory",
        "a user agent naming this integration and its version",
        "stores none on disk",
    ):
        assert phrase in text, phrase
