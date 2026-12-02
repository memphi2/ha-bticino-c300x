"""Every question the agent's modules ask about model and firmware, per station.

native_agent/test/device_questions_test.c evaluates them on a station made of
the three files the agent's detection reads. tests/fixtures/agent_device_questions.json
pins the answers; it was written by this test from the agent's code
(C300X_WRITE_DEVICE_QUESTIONS=1) and by nobody's hand.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from native_build import NATIVE, agent_archive, sources_naming

PINNED = Path(__file__).parent / "fixtures/agent_device_questions.json"
PROBE = NATIVE / "test/device_questions_test.c"
SRC = NATIVE / "src"

# model and firmware in the vendor's web server file, the Qt 5 library, the C100X display program
STATIONS = {
    "c300x-1.7.19": ("C300X", "1.7.19", False, False),
    "c300x-2.0.2": ("C300X", "2.0.2", False, False),
    "c300x-3.0.6": ("C300X", "3.0.6", True, False),
    "c100x-1.5.8": ("C100X", "1.5.8", True, True),
    "c300x-unknown-firmware-1.7.5": ("C300X", "1.7.5", False, False),
    "c300x-unknown-firmware-3.0.5": ("C300X", "3.0.5", True, False),
    "c100x-unknown-firmware-1.5.9": ("C100X", "1.5.9", True, True),
    "unknown-model": ("F454", "1.0.0", False, False),
    "unsupported-model-c3x2": ("C3X2", "1.0.0", True, False),
    "no-model-file": (None, None, False, False),
    "c300x-identity-refused": ("C300X", "1.7.19", True, False),
    "c100x-identity-refused": ("C100X", "1.5.8", True, False),
}


@pytest.fixture(scope="module")
def answers(tmp_path_factory):
    folder = tmp_path_factory.mktemp("device-questions")
    named, qt5, c100x, binary = (folder / name for name in ("dbfiles_ws.xml", "libQt5Core.so.5", "BtClass100", "probe"))
    curl = os.environ.get("CURL_INCLUDE_DIR", "")
    result = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
         *([f"-idirafter{curl}"] if curl else []),
         f"-DC300X_QT5_DISPLAY_MARKER={json.dumps(str(qt5))}",
         f"-DC300X_C100X_DISPLAY_MARKER={json.dumps(str(c100x))}",
         f"-DC300X_DEVICE_INFO_XML={json.dumps(str(named))}",
         f"-DC300X_FIRMWARE_INFO_XML={json.dumps(str(named))}",
         str(PROBE), *sources_naming("C300X_DEVICE_INFO_XML", "C300X_FIRMWARE_INFO_XML"),
         str(agent_archive(sanitize=True)), "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    found = {}
    for station, (model, firmware, has_qt5, has_c100x) in STATIONS.items():
        for path, present in ((qt5, has_qt5), (c100x, has_c100x), (named, model is not None)):
            path.unlink(missing_ok=True)
            if present:
                path.write_text(
                    f"<root><webserver_type>{model}</webserver_type><ver_webserver>{firmware}</ver_webserver></root>\n"
                    if path is named else "")
        result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60,
                                env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"})
        assert result.returncode == 0 and result.stderr == "", result.stderr
        found[station] = dict(line.split("=", 1) for line in result.stdout.splitlines())
    return found


def test_every_station_answers_as_pinned(answers):
    if os.environ.get("C300X_WRITE_DEVICE_QUESTIONS") == "1":
        PINNED.write_text(json.dumps(answers, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    pinned = json.loads(PINNED.read_text(encoding="utf-8"))
    assert set(pinned) == set(STATIONS)
    for station in STATIONS:
        differing = {name: (pinned[station].get(name), answers[station].get(name))
                     for name in pinned[station].keys() | answers[station].keys()
                     if pinned[station].get(name) != answers[station].get(name)}
        assert not differing, f"{station}: (pinned, now) {differing}"


def test_the_stations_are_told_apart(answers):
    """The pinned answers are not one answer twelve times."""

    assert len({json.dumps(answer, sort_keys=True) for answer in answers.values()}) >= 9


def _squeezed(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _asked() -> list[tuple[str, int, str]]:
    """(file, times, expression) of every question the probe evaluates in the agent's words."""

    probe = PROBE.read_text(encoding="utf-8").split("int main(void)")[1]
    asked = [(file, int(times), _squeezed(expression)) for file, times, expression in
             re.findall(r'ASK(?:_TEXT)?\("[^"]+", "([^"]+)", (\d+),\s*(.*?)\);\n', probe, flags=re.S)]
    asked += [(file, int(times), _squeezed(expression)) for expression, file, times in
              re.findall(r"if \((.*?)\) family = [^;]+; /\* ASK (\S+) (\d+) \*/", probe)]
    return asked


def test_the_probe_asks_in_the_words_of_the_agent():
    asked = _asked()
    assert len(asked) >= 20
    for file, times, expression in asked:
        assert _squeezed((SRC / file).read_text(encoding="utf-8")).count(expression) == times, (file, expression)


def test_no_question_about_the_model_is_left_out():
    """Each place that reads the model outside the detection is one of the probe's questions."""

    asked = _asked()
    for source in sorted(SRC.glob("*.c")):
        if source.name == "device_detect.c":
            continue
        text = _squeezed(source.read_text(encoding="utf-8"))
        expected = sum(times * expression.count("c300x_device_model()")
                       for file, times, expression in asked if file == source.name)
        assert text.count("c300x_device_model()") == expected, source.name
        reads_profile = "profile.model==" in text or "profile.model!=" in text
        assert reads_profile == (source.name in ("c100x_activation.c", "floor_bell.c", "camera_catalog.c")), source.name
