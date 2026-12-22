"""Panel entry metadata and bounded UTF-8 input."""

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x import panel_controls, panel_entry
from custom_components.bticino_c300x.smart_home import detail_rows


@pytest.mark.parametrize(
    ("domain", "state", "attrs", "kind", "initial"),
    [
        ("input_number", "0.25", {"min": -1, "max": 1, "step": 0.25}, "number", "0.25"),
        ("input_text", "Öl & Käse", {"max": 50}, "text", "Öl & Käse"),
        ("counter", "42", {}, "integer", "42"),
        ("timer", "paused", {"duration": "00:02:30"}, "duration", "150"),
        (
            "input_datetime",
            "2028-02-29 17:30:00",
            {"has_date": True, "has_time": True},
            "datetime",
            "2028-02-29 17:30",
        ),
        ("date", "2028-02-29", {}, "date", "2028-02-29 00:00"),
        ("time", "15:30:00", {}, "time", "1900-01-01 15:30"),
    ],
)
def test_editor_metadata(domain, state, attrs, kind, initial):
    lines = detail_rows(State(domain + ".demo", state, attrs)).decode().splitlines()
    spec = next(line.split("\t")[-1] for line in lines if "\t=" in line)
    assert spec.partition("|")[0] == kind
    assert bytes.fromhex(spec.split("|")[-1]).decode() == initial


def test_keyboard_transport_and_validation():
    state = State("input_text.demo", "", {"max": 96})
    ctrl = next(iter(panel_controls.options(state).values()))
    text = "äöüÄÖÜß" * 13 + "Ö" * 5
    line = f"151 ={ctrl.key} {text}"
    assert panel_entry.command((line + "\n").encode()) == line
    assert ctrl.typed(state, text) == ("set_value", {"value": text})
    assert panel_entry.command((line + "a\n").encode()) is None
    assert panel_entry.command(b"151 =1234567890 x\xff\n") is None
    assert panel_entry.command("V 0 ä\n".encode()) is None
    for invalid in ("x\nV 0", "x\t", "🙂", text + "a"):
        with pytest.raises(ValueError):
            ctrl.typed(state, invalid)


def test_map_drag_lines_pass_after_many_redraws():
    # The longest slider and map drag lines fit; anything longer is no command.
    assert panel_entry.command(b"191 ?0123456789 1000\n") == "191 ?0123456789 1000"
    drag = b"M 999999 -99999 -9999 -9999 -9999 -9999\n"
    assert panel_entry.command(drag) == drag[:-1].decode()
    longest = b"1" * 47 + b"\n"
    assert len(longest) == 48 and panel_entry.command(longest) == "1" * 47
    assert panel_entry.command(b"1" * 48 + b"\n") is None


def test_no_password_in_editor_data():
    assert detail_rows(State("text.demo", "secret", {"mode": "password"})) == b"?\n"


@pytest.mark.parametrize("language", ["D", "E"])
@pytest.mark.parametrize(
    ("domain", "raw", "attrs"),
    [
        ("calendar", "off", {"supported_features": 1}),
        ("timer", "idle", {"duration": "00:01:30"}),
        ("valve", "open", {"supported_features": 4, "current_position": 30}),
        ("climate", "heat", {"supported_features": 1, "temperature": 22, "min_temp": 5, "max_temp": 30}),
        ("input_datetime", "2028-02-29 12:45:00", {"has_date": True, "has_time": True}),
        ("input_number", "0.25", {"min": -1, "max": 1, "step": 0.25}),
        ("input_text", "Öl & Käse", {"max": 50}),
        ("siren", "off", {"supported_features": 27}),
    ],
)
def test_native_entry_preview(language, domain, raw, attrs):
    import os
    import subprocess
    from pathlib import Path

    from custom_components.bticino_c300x.smart_home import tile

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build the host panel first")
    state = State(domain + ".demo", raw, attrs)
    init = f"!{language}10000000000000:0:0060\n".encode()
    payload = (
        init
        + tile(0, state.entity_id, state, de=language == "D")
        + detail_rows(state, de=language == "D")
        + b"+\n"
    )
    image = subprocess.run(
        [binary, "--entry"], input=payload, capture_output=True, timeout=5, check=True
    ).stdout
    header = b"P6\n1024 600\n255\n"
    assert image.startswith(header) and len(image) == len(header) + 1024 * 600 * 3


@pytest.mark.parametrize(
    "bounds",
    [
        None,
        (1, 2),
        (1, 0, 1),
        (0, 1, 0),
        (0, 1, -1),
        (0, float("inf"), 1),
        (False, 1, 1),
    ],
)
def test_invalid_ranges_rejected_by_editor_and_command(bounds):
    from custom_components.bticino_c300x.panel_controls import Control

    state = State("number.level", "1")
    control = Control("Level", "set_value", "value", bounds, editor=True)
    with pytest.raises(ValueError):
        panel_entry.metadata(state, control)
    with pytest.raises(ValueError):
        control.typed(state, "1")


def test_panel_input_rejections():
    from custom_components.bticino_c300x.panel_controls import Control

    seek = Control("Seek", "media_seek")
    with pytest.raises(ValueError):
        _ = seek.key
    with pytest.raises(ValueError):
        seek.resolve(None)
    with pytest.raises(ValueError):
        Control("Heat", "set_temperature", "target_temp_low").resolve(None)
    for domain, field, value in (
        ("date", "date", "2026-2-2"),
        ("text", "value", "a" * 3),
        ("todo", "item", " "),
        ("number", "value", "abc"),
    ):
        control = Control("Set", "set_value", field, editor=True)
        with pytest.raises(ValueError):
            control.typed(State(f"{domain}.test", "1", {"max": 2}), value)
