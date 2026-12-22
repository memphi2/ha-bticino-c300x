"""Per-page panel dimensions in the Home Assistant options form."""

from itertools import product

import pytest

from custom_components.bticino_c300x import panel_pages

PAGE = {"name": "Office", "entities": [f"sensor.office_{n}" for n in range(8)]}


def normalized(**changes):
    return panel_pages.layout({panel_pages.ROOMS: [PAGE | changes]})[1][0]


@pytest.mark.parametrize("card", ["tiles", "grid", "entities", "glance"])
@pytest.mark.parametrize(("columns", "rows"), list(product(range(1, 5), repeat=2)))
def test_grid_dimensions(card, columns, rows):
    page = normalized(card=card, columns=float(columns), rows=float(rows))
    assert page["columns"] == columns and isinstance(page["columns"], int)
    assert page["rows"] == rows and isinstance(page["rows"], int)
    assert page["entities"] == PAGE["entities"]
    assert normalized(**page) == page


@pytest.mark.parametrize("axis", ["columns", "rows"])
def test_optional_axis(axis):
    fields = panel_pages.layout_selector().config["fields"]
    field = fields[axis]
    assert not field["required"] and "default" not in field
    config = field["selector"].config
    assert (config["min"], config["max"], config["step"]) == (1, 4, 1)
    assert axis not in normalized()
    assert normalized(**{axis: 2}) == normalized() | {axis: 2}


@pytest.mark.parametrize("axis", ["columns", "rows"])
@pytest.mark.parametrize("value", [True, False, None, "1", 0, 5, 1.5, float("nan")])
def test_bad_dimension(axis, value):
    with pytest.raises(ValueError):
        normalized(**{axis: value})


def test_grid_uses_one_column_setting():
    options = {"columns": 3}
    assert normalized(card="grid", settings=options) == normalized(
        card="grid", columns=3
    )
    assert options == {"columns": 3}
    with pytest.raises(ValueError):
        normalized(card="grid", settings=options, columns=2)


@pytest.mark.parametrize("card", sorted(panel_pages.GRID_LAYOUTS))
def test_supported_layouts(card):
    settings = (
        {"entity": PAGE["entities"][0], "state": "1"} if card == "conditional" else {}
    )
    page = normalized(card=card, settings=settings, columns=4, rows=4)
    assert page["columns"] == page["rows"] == 4


@pytest.mark.parametrize("card", ["map", "clock", "date", "energy", "history-graph"])
def test_fixed_layouts(card):
    with pytest.raises(ValueError, match="fixed layout"):
        normalized(card=card, columns=2)


def test_sixteen_slots_do_not_overlap():
    rooms = [
        {"name": f"Room {i}", "entities": [f"sensor.item_{i}_{k}" for k in range(16)]}
        for i in range(5)
    ]
    mapping = {}
    tabs, _, _ = panel_pages.navigation({panel_pages.ROOMS: rooms}, mapping)
    assert tabs == [7, 8, 9, 10, 11]
    assert len(mapping) == 80
    for page in tabs:
        for i in range(16):
            slot = panel_pages.first_slot(page) + i
            assert panel_pages.page_for(slot) == page
            assert mapping[slot] == f"sensor.item_{page - 7}_{i}"
    assert max(mapping) < panel_pages.first_slot(12)
    assert panel_pages.grid({}, 16) == (4, 4)
    assert panel_pages.grid({"rows": 2}, 16) == (4, 2)
    assert panel_pages.grid({"columns": 2}, 16) == (2, 4)
    with pytest.raises(ValueError):
        normalized(entities=[f"sensor.a_{i}" for i in range(17)])


@pytest.mark.parametrize(("columns", "rows"), list(product(range(1, 5), repeat=2)))
def test_native_grid(columns, rows):
    import io
    import os
    import subprocess
    from pathlib import Path

    from homeassistant.core import State
    from PIL import Image, ImageStat

    from custom_components.bticino_c300x.smart_home import tile

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    layout = (
        f"!E10000000000G00:B0:60\n~B\tstar\tStudy\nGRID 11 {columns} {rows}\n".encode()
    )
    data = b"".join(
        tile(
            panel_pages.first_slot(11) + i,
            "switch.demo",
            State("switch.demo", "on", {"friendly_name": f"Switch {i}"}),
        )
        for i in range(columns * rows)
    )
    ppm = subprocess.run(
        [binary, "--preview"],
        input=layout + data + b"+\n",
        check=True,
        capture_output=True,
        timeout=5,
    ).stdout
    image = Image.open(io.BytesIO(ppm))
    for r in range(rows):
        for c in range(columns):
            x = 18 + c * (1000 // columns)
            y = 78 + r * (438 // rows)
            cell = image.crop((x, y, x + 1000 // columns - 12, y + 438 // rows - 14))
            assert max(ImageStat.Stat(cell).stddev) > 5


def test_preview_opens_another_page_for_screenshots():
    import os
    import subprocess
    from pathlib import Path

    from homeassistant.core import State

    from custom_components.bticino_c300x.smart_home import tile

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    rows = b"!E11000000000000:01:60\n" + tile(
        0, "switch.a", State("switch.a", "on", {"friendly_name": "First"})
    ) + tile(panel_pages.first_slot(1), "light.b", State("light.b", "off", {"friendly_name": "Second"}))

    def render(extra):
        return subprocess.run(
            [binary, "--preview"], input=rows + extra + b"+\n",
            check=True, capture_output=True, timeout=5,
        ).stdout

    assert render(b"SHOW 1\n") != render(b"")
    failed = subprocess.run(
        [binary, "--preview"], input=rows + b"SHOW 9\n+\n", capture_output=True, timeout=5
    )
    assert failed.returncode == 34


def test_full_standard_pages_and_first_custom_page():
    from custom_components.bticino_c300x.smart_home import PAGES, slots

    pages = {
        page: [f"{domains[0]}.unit_{i}" for i in range(16)]
        for page, domains in PAGES.items()
    }
    mapping = slots(pages)
    panel_pages.navigation({panel_pages.ROOMS: [PAGE]}, mapping)
    for n, (page, entities) in enumerate(pages.items()):
        for i, key in enumerate(entities):
            slot = panel_pages.first_slot(n) + i
            assert panel_pages.page_for(slot) == n
            assert mapping[slot] == key
        with pytest.raises(ValueError):
            slots({page: entities + [entities[0] + "_extra"]})
    assert mapping[panel_pages.first_slot(len(PAGES))] == PAGE["entities"][0]


def test_new_stack_drops_the_form_default_dimensions():
    from custom_components.bticino_c300x.config_flow_panel_order import set_layout

    row = {"name": "Hall", "entities": ["sensor.demo"]}
    set_layout(row, {"card": "vertical-stack", "columns": 4, "rows": 2})
    assert "columns" not in row and "rows" not in row
    set_layout(row, {"card": "vertical-stack", "columns": 2, "rows": 2})
    assert (row["columns"], row["rows"]) == (2, 2)


@pytest.mark.parametrize("card", ["clock", "date"])
def test_time_page_saves_without_tiles_or_area(card):
    for extra in ({"entities": ["sensor.office_0"]}, {"area": "office"}):
        with pytest.raises(ValueError):
            panel_pages.layout(
                {panel_pages.ROOMS: [{"name": "Time", "card": card, **extra}]},
                editing=True,
            )
    rooms = panel_pages.layout(
        {panel_pages.ROOMS: [{"name": "Time", "card": card}]}, editing=True
    )[1]
    assert rooms[0]["card"] == card
