"""Synthetic touch coverage of panel pages with uneven rows and dense grids."""

import io
from datetime import UTC, datetime, timedelta
from itertools import combinations, product

import pytest
from homeassistant.core import State
from PIL import Image

from custom_components.bticino_c300x.panel_canvas import fit_background, render
from custom_components.bticino_c300x.panel_map import point

KINDS = (
    "gauge",
    "entities",
    "area",
    "glance",
    "grid",
    "horizontal-stack",
    "vertical-stack",
    "conditional",
    "alert",
    "activity",
)
NOW = datetime(2026, 8, 31, 12, 0, tzinfo=UTC)


def scene(kind, cols, levels, index=0, size=16):
    opts = {"columns": cols, "rows": levels}
    if kind == "conditional":
        opts.update(entity="sensor.e0", state="0")
    rows = []
    history = {}
    for n in range(size):
        key = f"sensor.e{n}"
        value = "on" if kind == "alert" else str(n * 13)
        state = State(
            key,
            value,
            {"latitude": 0, "longitude": 0},
            last_updated=NOW - timedelta(minutes=n),
        )
        rows.append(
            (
                112 + n,
                key,
                "Werkstatt Bewegungsmelder " + str(n) if n % 2 else f"Zimmer {n}",
                value + " %",
                state,
            )
        )
        history[key] = [point(state)] if kind == "map" else [state]
    return render(kind, opts, rows, NOW, True, history, None, None, 0, (0, 0), index)


def assert_disjoint(hits):
    for (x, y, right, bottom), _ in hits:
        assert 0 <= x < right < 988 and 0 <= y < bottom < 424
    for ((x, y, r, b), _), ((a, t, u, v), _) in combinations(hits, 2):
        assert r < a or u < x or b < t or v < y


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("cols", "levels"), tuple(product(range(1, 5), repeat=2)))
def test_grid(kind, cols, levels):
    step = cols * levels
    visited = []
    first = None
    for index, start in enumerate(range(0, 16, step)):
        jpg, hits = scene(kind, cols, levels, index)
        assert Image.open(io.BytesIO(jpg)).size == (988, 424)
        assert_disjoint(hits)
        arrows = {target for rect, target in hits if isinstance(target, str)}
        assert arrows == ({"prev", "next"} if step < 16 else set())
        elements = [(rect, target) for rect, target in hits if isinstance(target, int)]
        if first is None:
            first = elements[0][0]
        assert first == elements[0][0]
        for n, ((x, _y, _, _), target) in enumerate(elements):
            assert x == 4 + n % cols * (988 // cols)
            assert target == 112 + start + n
            visited.append(target)
    assert visited == list(range(112, 128))


def test_same_location():
    _, hits = scene("map", 4, 2, size=8)
    assert_disjoint(hits)
    assert {i for _, i in hits if isinstance(i, int)} == set(range(112, 120))


def test_fallback_labels():
    from custom_components.bticino_c300x.panel_drawing import latin_label

    # The map credit's separator and copyright sign stay readable.
    assert latin_label("Küche 21°C · 2 m³ · 5 € ©").split() == [
        "Kueche",
        "21°C",
        "-",
        "2",
        "m3",
        "-",
        "5",
        "EUR",
        "(c)",
    ]


def test_mixed_history_keeps_state_changes_and_numeric_gaps():
    from custom_components.bticino_c300x.panel_canvas import Canvas, graph

    c = Canvas(False)
    rows = []
    data = {}
    for i, (key, values) in enumerate(
        [
            ("sensor.load", ("0", "unavailable", "10")),
            ("lock.door", ("locked", "unavailable", "unlocked")),
            ("binary_sensor.motion", ("off", "on", "off")),
            ("input_text.secret", ("hidden", "hidden", "hidden")),
        ]
    ):
        data[key] = [
            State(key, value, last_updated=NOW - timedelta(hours=6 - 2 * n))
            for n, value in enumerate(values)
        ]
        rows.append((i, key, key, values[-1], data[key][-1]))
    graph(c, "history-graph", rows, data, NOW, {})
    assert_disjoint(c.targets)
    assert {slot for _, slot in c.targets} == {0, 1, 2}
    # A missing state has no stripe. A missing measurement has no connecting line.
    bg = c.im.getpixel((0, 0))
    assert c.im.getpixel((600, 310)) == bg
    assert c.im.getpixel((280, 310)) != bg
    assert c.im.getpixel((900, 310)) != bg
    assert c.im.getpixel((280, 350)) != c.im.getpixel((510, 350))
    assert c.im.getpixel((483, 177)) != c.im.getpixel((950, 65))


def test_portrait_background_keeps_default_targets_distinct():
    background = io.BytesIO()
    Image.new("RGB", (200, 800)).save(background, "PNG")
    rows = [(i, f"sensor.e{i}", "Name", "Value", None) for i in range(8)]
    _, hits = render(
        "picture-elements",
        {},
        rows,
        NOW,
        False,
        {},
        fit_background(background.getvalue()),
        None,
        0,
        (0, 0),
        0,
    )
    assert_disjoint(hits)
    assert {slot for _, slot in hits} == set(range(8))


def test_glance_visible_parts_preserve_targets_and_fit_automatic_width():
    from custom_components.bticino_c300x.panel_boards import GLANCE_FIELDS, validate

    rows = []
    for i, (entity, value, attrs) in enumerate(
        (
            ("sensor.battery", "3", {"device_class": "battery"}),
            ("light.kitchen", "on", {}),
            ("climate.room", "heat", {}),
            ("switch.office", "off", {}),
            ("sensor.other", "123", {}),
        )
    ):
        rows.append((112 + i, entity, "Room", value, State(entity, value, attrs)))
    keys = [row[1] for row in rows]
    for size in (1, 2, 3):
        _, targets = render(
            "glance", {}, rows[:size], NOW, False, {}, None, None, 0, (0, 0), 0
        )
        assert targets[-1][0][2] >= 981
    for extra in ({}, {"rows": 4, "columns": 2}):
        images = set()
        for flags in product((False, True), repeat=3):
            opts = dict(zip(GLANCE_FIELDS, flags, strict=True))
            room = {"card": "glance", "settings": opts}
            if not any(flags):
                with pytest.raises(ValueError):
                    validate(room, keys)
                continue
            validate(room, keys)
            image, hits = render(
                "glance", opts | extra, rows, NOW, True, {}, None, None, 0, (0, 0), 0
            )
            assert [slot for rect, slot in hits] == [112, 113, 114, 115, 116]
            images.add(image)
        assert len(images) == 7


def test_unit_labels_without_readable_system_font(monkeypatch):
    from custom_components.bticino_c300x import panel_drawing as drawing

    original = drawing.ImageFont.truetype

    def unavailable(path, *args, **kwargs):
        if isinstance(path, str):
            raise OSError
        return original(path, *args, **kwargs)

    monkeypatch.setattr(drawing.ImageFont, "truetype", unavailable)
    try:
        for present in (False, True):
            drawing.system_font.cache_clear()
            drawing.font.cache_clear()
            monkeypatch.setattr(
                drawing.Path, "is_file", lambda path, present=present: present
            )
            canvas = drawing.Canvas(False)
            canvas.text(200, 100, "Küche 20 °C")
            assert not drawing.font(22)[1]
            reference = drawing.Canvas(False)
            reference.text(200, 100, "Kueche 20 °C")
            assert canvas.im.tobytes() == reference.im.tobytes()
    finally:
        drawing.system_font.cache_clear()
        drawing.font.cache_clear()


@pytest.mark.parametrize("child", ["gauge", "history-graph"])
def test_stack_entry_shortens_a_long_name_but_keeps_the_reading(monkeypatch, child):
    from custom_components.bticino_c300x import panel_drawing as drawing

    drawn = []
    original = drawing.ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(drawing.ImageDraw.ImageDraw, "text", record)
    now = datetime(2026, 5, 6, 7, 8, tzinfo=UTC)
    name = "Example Station Basement Device CPU temperature of the main board"
    rows = [
        (112 + i, key, name, "42.5 °C", State(key, "42.5"))
        for i, key in enumerate(("sensor.board_a", "sensor.board_b", "sensor.board_c"))
    ]
    opts = {"children": {row[1]: child for row in rows}}
    render("grid", opts, rows, now, False, {}, None, None, 0, (0, 0), 0)
    labels = [t for t in drawn if t.startswith("Example")]
    assert len(labels) == 3
    for label in labels:
        assert label.endswith("... · 42.5 °C")


def test_statistics_graph_rounds_its_axis_and_tells_long_names_apart(monkeypatch):
    from custom_components.bticino_c300x import panel_drawing as drawing

    drawn = []
    original = drawing.ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(drawing.ImageDraw.ImageDraw, "text", record)
    end = datetime(2026, 5, 6, 8, 0, tzinfo=UTC)
    device = "Example Station Basement Device Monitor"
    rows, data = [], {}
    for i, (part, low) in enumerate((("CPU load", 1.9626), ("CPU temperature", 21.556))):
        key = f"sensor.board_{i}"
        rows.append((112 + i, key, f"{device} {part}", "-", State(key, "1")))
        data[key] = [
            {"start": end.timestamp() - h * 3600, "mean": low + h % 3 * 4.8985}
            for h in range(12, 0, -1)
        ]
    render("statistics-graph", {"hours": 12}, rows, end, False, data, None, None, 0, (0, 0), 0)
    assert [t for t in drawn if t[0].isdigit() and ":" not in t] == ["40", "30", "20", "10", "0"]
    assert {"load", "temperature"} <= set(drawn)
    drawn.clear()
    short = [
        (slot, key, part, *rest)
        for (slot, key, _, *rest), part in zip(rows, ("Attic", "Cellar"), strict=True)
    ]
    render("statistics-graph", {"hours": 12}, short, end, False, data, None, None, 0, (0, 0), 0)
    assert {"Attic", "Cellar"} <= set(drawn)
    # A flat series gets a range around its value.
    assert [label for _, label in drawing.ticks(20, 20)] == [
        "21.0",
        "20.5",
        "20.0",
        "19.5",
        "19.0",
    ]


def test_axis_labels_of_huge_values_stay_short_and_distinct():
    from custom_components.bticino_c300x import panel_drawing as drawing

    def labels(lo, hi):
        return [label for _, label in drawing.ticks(lo, hi)]

    assert labels(0, 3.2e10) == ["40G", "30G", "20G", "10G", "0"]
    # A large counter that changes little keeps labels that differ.
    assert labels(1.2e9, 1.21e9) == ["1.210G", "1.208G", "1.206G", "1.204G", "1.202G", "1.200G"]
    # Labels that fit stay plain numbers.
    assert labels(0, 25e6) == ["25000000", "20000000", "15000000", "10000000", "5000000", "0"]
    assert labels(0, 100) == ["100", "80", "60", "40", "20", "0"]
    assert labels(0, 5e-7) == ["5e-07", "4e-07", "3e-07", "2e-07", "1e-07", "0"]
    for lo, hi in ((123456.7, 123456.7), (12345.21, 12345.29), (0, 12000), (-1234.56, -1234.55), (-12.3456, -12.3455), (-25e6, 0)):
        shown = [drawing.fit(label, 15, 79) for label in labels(lo, hi)]
        assert shown == labels(lo, hi) and len(set(shown)) == len(shown), (lo, hi, shown)
