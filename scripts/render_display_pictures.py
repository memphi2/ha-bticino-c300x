#!/usr/bin/env python3
"""Render the documentation pictures of the display pages on this PC.

The project's own pages from ``device_qml/`` run in Qt 5 at the station's
800 x 480. Everything a page takes from the station (page frame, buttons,
switches, icons, background) is a stand-in drawn here; no file of a station is
read. The answers the pages load come from the integration's own payload code
with example values, over a server that only this PC can reach.

Needs Home Assistant, PyQt5 and Pillow, and the fonts Ubuntu and DejaVu Sans::

    python scripts/render_display_pictures.py --output docs/images/readme
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / "device_qml"
GREEN = "#58d68d"

# Drawn for these pictures; the names are the ones the project's pages ask for.
_BOX = '<rect width="{w}" height="{h}" rx="{r}" fill="{fill}" fill-opacity="{alpha}"/>'
_ROUND = '<circle cx="15" cy="15" r="{r}" fill="{fill}" stroke="#ffffff" stroke-width="2"/>'


def _svg(width: int, height: int, body: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">{body}</svg>\n'


def _box(width: int, height: int, fill: str, alpha: float, radius: int = 4) -> str:
    return _svg(width, height, _BOX.format(w=width, h=height, r=radius, fill=fill, alpha=alpha))


def _pill(alpha: float) -> str:
    return _svg(70, 34, '<rect x="1" y="1" width="68" height="32" rx="16" fill="#ffffff" '
                        f'fill-opacity="{alpha}" stroke="#ffffff" stroke-width="2"/>')


def _arrow(color: str) -> str:
    return _svg(24, 28, f'<path d="M17 4 L7 14 L17 24" fill="none" stroke="{color}" stroke-width="2.5"/>')


IMAGES = {
    "images/arrow-left_icon.svg": _arrow("#ffffff"),
    "images/arrow-left_icon_p.svg": _arrow("#f1c40f"),
    "images/first_configuration/list_btn.svg": _box(360, 60, "#06162e", 0.55),
    "images/first_configuration/list_btn_p.svg": _box(360, 60, "#4d8fc0", 0.7),
    "images/keylock_icon-small.svg": _svg(
        44, 24, '<g fill="none" stroke="#ffffff" stroke-width="3"><circle cx="35" cy="12" r="6"/>'
                '<path d="M29 12 H3 M8 12 V19 M15 12 V19"/></g>'),
    "images/ringtones/switch-bg_btn.svg": _pill(0),
    "images/ringtones/switch-bg_btn_p.svg": _pill(0.22),
    "images/ringtones/switch_btn.svg": _svg(30, 30, _ROUND.format(r=13, fill="none")),
    "images/ringtones/switch_btn_p.svg": _svg(30, 30, _ROUND.format(r=13, fill="#ffffff")),
    "images/ringtones/enable_icon.svg": _svg(30, 30, '<path d="M15 9 V21" stroke="#ffffff" stroke-width="2"/>'),
    "images/ringtones/disable_icon.svg": _svg(30, 30, _ROUND.format(r=5, fill="none")),
    "images/settings/act_btn.svg": _box(360, 60, "#0a1c36", 0.45),
    "images/settings/act_btn_p.svg": _box(360, 60, "#4d8fc0", 0.7),
    "images/settings/list_btn.svg": _box(360, 60, "#040d1f", 0.62),
    "images/settings/list_btn_p.svg": _box(360, 60, "#4d8fc0", 0.7),
    "images/settings/list_option_btn.svg": _box(236, 50, "#040d1f", 0.62),
    "images/settings/list_option_btn_p.svg": _box(236, 50, "#4d8fc0", 0.7),
    "images/settings/medium_list_btn.svg": _box(360, 60, "#040d1f", 0.62),
}

TEXT = """import QtQuick 2.15
Text { textFormat: Text.PlainText; font.family: "Ubuntu"; font.weight: Font.Light }
"""
MODULES = {
    "Components": {
        "Page": """import QtQuick 2.15
import Components.Styles 1.0
Item {
    id: root
    width: 800; height: 480
    property bool showBackButton: false
    property string headerLabel: ""
    property alias header: bar
    property alias backButton: back
    property alias waitIcon: wait
    signal backClicked()
    Rectangle { id: bar; width: parent.width; height: 78; color: "#0a1c36"; opacity: 0.35 }
    Item { id: wait; visible: false }
    Item {
        id: back
        visible: root.showBackButton
        x: 40; y: 18; width: 187; height: 42
        Rectangle { anchors.fill: parent; radius: 4; color: "#040d1f"; opacity: 0.75 }
        Image { x: 14; anchors.verticalCenter: parent.verticalCenter; source: "../images/arrow-left_icon.svg" }
        UbuntuLightText { anchors.centerIn: parent; text: "Back"; color: "white"; font.pixelSize: 20 }
        MouseArea { anchors.fill: parent; onClicked: root.backClicked() }
    }
    UbuntuLightText { anchors.centerIn: bar; text: root.headerLabel; color: "white"; font.pixelSize: 22 }
}
""",
        "BeepingMouseArea": "import QtQuick 2.15\nMouseArea {}\n",
        "BasicButton": """import QtQuick 2.15
Item {
    id: root
    property bool checked: false
    property bool checkable: true
    property Component style
    signal touched()
    signal mouseClicked()
    implicitWidth: look.item ? look.item.implicitWidth : 0
    implicitHeight: look.item ? look.item.implicitHeight : 0
    Loader {
        id: look
        anchors.centerIn: parent
        sourceComponent: root.style
        onLoaded: if (item.checked !== undefined) item.checked = Qt.binding(function() { return root.checked })
    }
    MouseArea { anchors.fill: parent; onClicked: { root.touched(); root.mouseClicked() } }
}
""",
    },
    "Components/Styles": {
        "UbuntuLightText": TEXT,
        "CheckableButtonStyle": """import QtQuick 2.15
Item {
    property bool checked: false
    property string defaultImage
    property string checkedImage
    property string defaultIconLeft
    property string defaultIconRight
    property string checkedIconLeft
    property string checkedIconRight
    implicitWidth: 70; implicitHeight: 34
    function file(name) { return name ? "../../" + name : "" }
    Image { source: file(checked ? checkedImage : defaultImage) }
    Image { x: 2; y: 2; source: file(checked ? checkedIconLeft : defaultIconLeft) }
    Image { x: 38; y: 2; source: file(checked ? checkedIconRight : defaultIconRight) }
}
""",
        "IconAndLabelStyle": """import QtQuick 2.15
Item {
    property string defaultImage
    property string pressedImage
    property string description
    property alias background: back
    implicitWidth: back.width; implicitHeight: back.height
    Image { id: back; source: defaultImage ? "../../" + defaultImage : "" }
    UbuntuLightText { anchors.centerIn: parent; text: description; color: "white"; font.pixelSize: 18 }
}
""",
    },
    "Components/Settings": {
        "ConfirmPopup": """import QtQuick 2.15
Item {
    property int sourceSizeWidth
    property int sourceSizeHeight
    property int maxLine
    property string message
    signal deleteClicked()
    signal cancelClicked()
}
""",
    },
    "BtObjects": {
        "ScreenState": "import QtQuick 2.15\nQtObject { enum Values { ScreenOff, Freeze, Normal, ForcedNormal } }\n",
    },
}

FRAME = """import QtQuick 2.15
import "js/c300x_ha.js" as Api
Rectangle {
    id: frame
    width: 800; height: 480
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: "#2b2f9e" }
        GradientStop { position: 0.5; color: "#2a53ab" }
        GradientStop { position: 1; color: "#1f7f95" }
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: "#30120a40" }
            GradientStop { position: 1; color: "#00000000" }
        }
    }
    property QtObject trsl: QtObject { property string language: "en"; property string empty: "" }
    property QtObject global: QtObject {
        property QtObject screenState: QtObject {
            property int state: 2
            signal stateChangedInt(int old_state, int new_state)
            function enableState(value) {}
            function disableState(value) {}
        }
        function clearScreenForVde(x, y, w, h) {}
    }
    property QtObject tabView: QtObject { function activateTab(page) {} }
    property QtObject homePage: QtObject {}
    property QtObject alarmPage: QtObject {}
    property QtObject c300xDisplayPreferences: QtObject {
        property string uiBaseUrl: "BASE_URL"
        property bool feedbackEnabled: true
        property bool ready: true
        property bool busy: false
        property string label: "Status messages"
        function load() { Api.useBaseUrl(uiBaseUrl) }
        function setFeedbackEnabled(value) {}
    }
    function installPopup(popup) {}
    function dismissPopup() {}
    Loader { id: shown; objectName: "shown"; x: OFFSET_X; y: OFFSET_Y; width: PAGE_WIDTH; height: PAGE_HEIGHT; source: "PAGE.qml" }
    property alias page: shown.item
    property bool loaded: !!page && (page.pageCount > 0 || page.alarmOnline === true || page.reachable === true)
    function openPage() { page.aboutToShow() }
    function closePage() { if (page.aboutToHide) page.aboutToHide(); else page.hidden() }
    function open(index) { Api.dashboardSelectPage(index, {text: "", color: ""}, page) }
    function energy(view) {}
    function detail(entity, section) {
        for (var i = 0; i < page.items.length; i++)
            if (page.items[i].entity_id === entity) { page.openDetails(page.items[i]); page.detailSection = section }
    }
    function takeSteps() { STEPS }
}
"""


def _light(name: str, on: bool, brightness: int | None = None) -> tuple[str, dict]:
    attributes = {"friendly_name": name, "supported_color_modes": ["onoff" if brightness is None else "brightness"]}
    if brightness is not None:
        attributes["brightness"] = round(brightness * 2.55)
    return "on" if on else "off", attributes


def example_states() -> dict[str, dict[str, tuple[str, dict]]]:
    """Entities of an invented home, by display page."""

    def light(*args):
        return _light(*args)

    bathroom = light("Bathroom light", True, 80)
    bathroom[1].update(supported_color_modes=["color_temp", "hs"], color_mode="hs", hs_color=(120, 60),
                       min_color_temp_kelvin=2200, max_color_temp_kelvin=6500)
    return {
        "General": {
            "switch.night_mode": ("off", {"friendly_name": "Night mode"}),
            "script.leaving_home": ("off", {"friendly_name": "Leaving Home"}),
            "sensor.station_temperature": ("44.3", {
                "friendly_name": "Station temperature", "device_class": "temperature", "unit_of_measurement": "°C"}),
            "sensor.station_cpu": ("7.1", {"friendly_name": "Station CPU load", "unit_of_measurement": "%"}),
            "binary_sensor.windows": ("off", {"friendly_name": "All windows", "device_class": "window"}),
            "binary_sensor.intrusion": ("off", {"friendly_name": "Intrusion alarm", "device_class": "safety"}),
            "binary_sensor.leak": ("off", {"friendly_name": "Water leak alarm", "device_class": "moisture"}),
            "binary_sensor.battery": ("off", {"friendly_name": "Low battery alarm", "device_class": "battery"}),
        },
        "Shutters": {
            "cover.living": ("open", {"friendly_name": "Living room shutter", "current_position": 100,
                                      "supported_features": 15, "device_class": "shutter"}),
        },
        "Climate": {
            "climate.living": ("heat", {
                "friendly_name": "Living room", "current_temperature": 21.4, "temperature": 21.5, "min_temp": 7,
                "max_temp": 28, "target_temp_step": 0.5, "hvac_modes": ["off", "heat"], "supported_features": 1}),
        },
        "Lights": {
            "light.hall": light("Hall light", True, 90), "light.shelf": light("Shelf light", False),
            "light.bathroom": bathroom, "light.shower": light("Shower light", False, 0),
            "light.dining": light("Dining light", True), "light.sofa": light("Sofa light", False),
            "light.cabinet": light("Cabinet light", False), "light.floor": light("Floor lamp", False, 0),
        },
        "Media": {
            "media_player.living": ("playing", {
                "friendly_name": "Living room", "media_title": "Morning show", "media_artist": "Example Radio",
                "volume_level": 0.2, "is_volume_muted": False, "shuffle": False, "repeat": "off",
                "supported_features": 1 | 4 | 8 | 16 | 32 | 128 | 256 | 16384 | 32768 | 262144}),
        },
    }


def example_energy() -> dict:
    """The energy page of an invented day until 16:30."""

    from custom_components.bticino_c300x.dashboard_energy import (
        EnergyDay,
        energy_page,
        energy_sources,
    )
    from custom_components.bticino_c300x.dashboard_energy_power import (
        power_history_from_statistics,
        power_history_payload,
    )

    devices = {"Oven": 1250, "Heat pump": 1220, "Dishwasher": 620, "Washing machine": 410, "Home office": 133,
               "Fridge": 95, "Network socket": 62, "Media strip": 33, "Robot vacuum": 9, "Standby": 4}
    sources = energy_sources({"energy_sources": [
        {"type": "grid", "stat_energy_from": "grid", "stat_energy_to": "export", "stat_cost": "cost",
         "stat_compensation": "refund", "stat_rate": "grid_power", "name": "Grid"},
        {"type": "solar", "stat_energy_from": "solar", "stat_rate": "solar_power"},
        {"type": "battery", "stat_energy_from": "discharge", "stat_energy_to": "charge", "stat_rate": "battery_power"},
    ], "device_consumption": [
        {"stat_consumption": f"sensor.d{index}_energy", "stat_rate": f"sensor.d{index}_power", "name": name}
        for index, name in enumerate(devices)]}, include_consumers=True)

    def hourly(*values: tuple[int, int, float]) -> list[float]:
        return [round(sum(value for first, last, value in values if first <= hour < last), 3) for hour in range(24)]

    day = EnergyDay(hours={
        "grid": hourly((0, 6, 0.35), (6, 8, 2.6), (8, 17, 0.32)), "export": hourly((11, 15, 0.26)),
        "solar": hourly((8, 10, 0.4), (10, 15, 0.95), (15, 17, 0.3)),
        "discharge": hourly((15, 17, 0.6)), "charge": hourly((10, 15, 0.3)),
    }, costs={"cost": 3.14, "refund": 0.08})
    page = energy_page(sources, day, {"grid_power": 3186.0, "solar_power": 300.0, "battery_power": 350.0},
                       language="en", currency="EUR", views=["now", "today", "power", "consumers", "balance"],
                       consumer_states={f"sensor.d{index}_power": SimpleNamespace(
                           state=str(watts), attributes={"unit_of_measurement": "W"})
                           for index, watts in enumerate(devices.values())})
    assert page is not None
    start = datetime(2026, 11, 25, tzinfo=UTC)

    def watts(entity: str, hour: float) -> float:
        sun = max(0.0, math.sin((hour - 8) / 9 * math.pi)) if 8 < hour < 17 else 0.0
        solar = 1700 * sun * (0.85 + 0.15 * math.sin(hour * 5))
        battery = -300 if 10 <= hour < 15 else 350 if hour >= 15 else 0
        home = 380 + 90 * math.sin(hour) + (3600 if 6 <= hour < 7.25 else 0)
        home += (1500 if 12 <= hour < 12.75 else 0) + (3500 if hour >= 16 else 0)
        return {"solar_power": solar, "battery_power": battery, "grid_power": home - solar - battery}[entity]

    entities = ("grid_power", "solar_power", "battery_power")
    statistics = {entity: [{"start": start.timestamp() + step * 300, "end": start.timestamp() + (step + 1) * 300,
                            "mean": watts(entity, step / 12)} for step in range(198)] for entity in entities}
    history = power_history_from_statistics(start, start + timedelta(days=1), frozenset(entities), statistics)
    page["energy"]["power"] = power_history_payload(sources, history, "en")
    return page


def answers() -> dict[str, dict]:
    """What the pages load, by path."""

    from custom_components.bticino_c300x import const, dashboard

    class States(dict):
        def async_all(self, *_args):
            return list(self.values())

    pages = example_states()
    states = States((entity, SimpleNamespace(entity_id=entity, state=state, attributes=attributes,
                                             last_changed=None, last_updated=None))
                    for entities in pages.values() for entity, (state, attributes) in entities.items())
    hass = SimpleNamespace(states=states, data={}, config=SimpleNamespace(language="en"),
                           services=SimpleNamespace(has_service=lambda *_args: False))
    entry = SimpleNamespace(entry_id="example", title="Home", runtime_data=None, data={
        const.CONF_DEVICE_UI_ENABLED: True}, options={
            "display_mode": "qml",
            const.CONF_DASHBOARD_NAVIGATION: "tabs",
            const.CONF_DASHBOARD_ENTITIES: list(states),
            const.CONF_DASHBOARD_PAGES: [{"name": name, "order": order} for order, name in enumerate(pages, 2)],
            const.CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {
                entity: {"page": name} for name, entities in pages.items() for entity in entities}})
    board = asyncio.run(dashboard.async_dashboard_payload(hass, entry))
    shown = {page["title"]: page for page in board["data"]["pages"]}
    home = {"title": "Home Assistant", "items": [{"kind": "weather"}], "badges": [
        {"state": "HA\nonline", "color": GREEN}, {"state": "Alarm\nOff"}, {"state": "25.11.\n16:39"}],
        "weather": {
            "available": True, "condition": "Cloudy", "condition_key": "cloudy", "temperature": "5.9 °C",
            "humidity": "98%", "wind": "10.4 km/h", "color": GREEN, "sunrise": "07:30", "sunset": "17:00",
            "updated": "", "forecast_1": {"time": "17:00-18:00", "condition": "Cloudy", "condition_key": "cloudy",
                                          "temperature": "5.8 °C"},
            "forecast_2": {"time": "18:00-19:00", "condition": "Cloudy", "condition_key": "cloudy",
                           "temperature": "5.3 °C"}}}
    agenda = {"title": "Agenda", "items": [], "badges": [], "agenda": {"events": [
        {"summary": summary, "when": when, "calendar": calendar} for summary, when, calendar in (
            ("Put out the paper bin", "25.11. 19:00", "Household"), ("Dentist", "26.11. 10:00", "Family"),
            ("Chimney sweep", "27.11. 08:00", "Household"), ("Parents' evening", "27.11. 19:30", "Family"),
            ("Swimming lesson", "28.11. 15:00", "Family"))]}}
    energy = {"items": [], "badges": [], **example_energy()}
    board["data"]["pages"] = [home, energy, *(shown[name] for name in ("General", "Shutters", "Climate", "Lights")),
                              agenda, shown["Media"]]
    commands = [{"command": command, "code_required": code, "ready": True}
                for command, code in (("disarm", True), ("arm_away", False), ("arm_night", False))]
    state = {
        "ok": True, "title": "Home", "instance_name": "Home", "integration_version": _version(),
        "preventReturnToHomepage": True, "navigation": "tabs", "device_ui_enabled": True,
        "alarm_configured": True, "dashboard_available": True, "actions": [],
        "alarm": {"entity_id": "alarm_control_panel.home", "state": "arming", "delay_remaining": 26,
                  "active_since": "2026-11-25T16:39:00", "commands": commands},
        "alarm_page_entity": {"kind": "button", "domain": "script", "entity_id": "script.leaving_home",
                              "name": "Leaving Home", "state_label": ""},
    }
    return {
        "/homeassistant": board, "/ui/state": state, "/ui/alarm/status": state,
        "/ui/status": {"ok": True, "home_assistant": "http://homeassistant.local:8123", "last_contact_age": 120,
                       "version": _version(), "firmware": "1.7.19"},
        "/ui/maintenance": {"ok": True, "reboot": True, "remove": True, "ssh": True},
        "/ui/maintenance/ssh": {"ok": True, "running": False},
        "/ui/events/status": {"ok": True, "revision": 1},
    }


def _version() -> str:
    return json.loads((ROOT / "custom_components/bticino_c300x/manifest.json").read_text())["version"]


class Station(ThreadingHTTPServer):
    """Answers the pages on this PC only."""

    daemon_threads = True

    def __init__(self) -> None:
        self.answers = answers()
        self.unknown: list[str] = []
        self.ending = threading.Event()
        super().__init__(("127.0.0.1", 0), Handler)


class Handler(BaseHTTPRequestHandler):
    server: Station

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/ui/events/next":
            self.server.ending.wait(60)
            return
        answer = self.server.answers.get(path)
        if answer is None:
            self.server.unknown.append(path)
        body = json.dumps(answer or {"ok": False}).encode()
        self.send_response(200 if answer else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


def write_pages(folder: Path) -> None:
    """The project's pages with Qt 5's import, next to the stand-ins."""

    (folder / "js").mkdir()
    for source in sorted((PAGES / "js").glob("*.js")):
        (folder / "js" / source.name).write_bytes(source.read_bytes())
    for source in sorted(PAGES.glob("*.qml")):
        text, count = re.subn(r"(?m)^import QtQuick 1\.1$", "import QtQuick 2.15", source.read_text(encoding="utf-8"))
        assert count == 1, source
        (folder / source.name).write_text(text, encoding="utf-8")
    for name, image in IMAGES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(image)
    for module, types in MODULES.items():
        target = folder / module
        target.mkdir(parents=True, exist_ok=True)
        version = "2.0" if module == "BtObjects" else "1.0"
        (target / "qmldir").write_text(f"module {module.replace('/', '.')}\n" + "".join(
            f"{name} {version} {name}.qml\n" for name in types))
        for name, text in types.items():
            (target / f"{name}.qml").write_text(text)


DASHBOARD = "HomeAssistant"
# Picture, page, and what brings the page into the shown state.
PICTURES = (
    ("display-start-en", DASHBOARD, ""),
    ("display-energy-flow-en", DASHBOARD, "open(1); energy('now')"),
    ("display-energy-power-en", DASHBOARD, "open(1); energy('power')"),
    ("display-energy-consumers-en", DASHBOARD, "open(1); energy('consumers')"),
    ("display-general-en", DASHBOARD, "open(2)"),
    ("display-lights-en", DASHBOARD, "open(5)"),
    ("display-light-detail-en", DASHBOARD, "open(5); detail('light.bathroom', 'color_mode')"),
    ("display-appointments-en", DASHBOARD, "open(6)"),
    ("display-media-player-en", DASHBOARD, "open(7); detail('media_player.living', '')"),
    ("display-more-en", DASHBOARD, "page.morePagesOpen = true"),
    ("display-alarmo-en", "Alarm",
     "page.selectCommand('disarm'); for (var i = 0; i < 4; i++) page.appendDigit(String(i))"),
    ("display-settings-home-assistant-en", "C300XSettings", ""),
)
# Where a page stands in the window, and the part of the window the picture shows.
WHOLE = (0, 0, 800, 480)
SETTINGS_AREA = (142, 60, 516, 380)
SETTINGS_PICTURE = (132, 40, 536, 400)


def render(output: Path) -> list[str]:
    """Write every picture; return what went wrong."""

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_QUICK_BACKEND"] = "software"
    os.environ["QML_DISABLE_DISK_CACHE"] = "1"
    # Qt only remarks on the desktop session it does not use here.
    os.environ.pop("XDG_SESSION_TYPE", None)
    from PyQt5.QtCore import QMetaObject, QObject, QUrl, qInstallMessageHandler
    from PyQt5.QtGui import QFontInfo, QGuiApplication
    from PyQt5.QtQuick import QQuickView
    from PyQt5.QtTest import QTest

    problems: list[str] = []
    messages: list[str] = []
    # Two notes about spellings the pages keep for the station's older Qt.
    notes = ("Implicitly defined onFoo properties in Connections are deprecated", "restoreMode has not been set")
    qInstallMessageHandler(lambda _kind, _context, text: messages.append(text) if not any(
        note in text for note in notes) else None)
    app = QGuiApplication.instance() or QGuiApplication(["render"])
    station = Station()
    threading.Thread(target=station.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="c300x-pictures-") as temporary:
            folder = Path(temporary)
            write_pages(folder)
            opened = []
            for name, page, steps in PICTURES:
                x, y, width, height = SETTINGS_AREA if page == "C300XSettings" else WHOLE
                values = {"BASE_URL": f"http://127.0.0.1:{station.server_port}", "OFFSET_X": x, "OFFSET_Y": y,
                          "PAGE_WIDTH": width, "PAGE_HEIGHT": height, '"PAGE.qml"': f'"{page}.qml"', "STEPS": steps}
                document = FRAME
                for key, value in values.items():
                    document = document.replace(key, str(value))
                frame_file = folder / f"Frame-{name}.qml"
                frame_file.write_text(document)
                view = QQuickView()
                view.engine().addImportPath(str(folder))
                view.setSource(QUrl.fromLocalFile(str(frame_file)))
                frame = view.rootObject()
                if frame is None or frame.property("page") is None:
                    return [f"{name}: {message}" for message in messages]
                view.show()
                QMetaObject.invokeMethod(frame, "openPage")
                opened.append((name, page, steps, view, frame))
            for _ in range(200):
                if all(frame.property("loaded") for *_, frame in opened):
                    break
                QTest.qWait(50)
            else:
                problems.append("not loaded: " + ", ".join(
                    name for name, *_, frame in opened if not frame.property("loaded")))
            # One round of the event loop for the views the loaded data creates.
            QTest.qWait(300)
            for _name, _page, steps, _view, frame in opened:
                QMetaObject.invokeMethod(frame, "takeSteps")
                if wanted := re.search(r"energy\('(\w+)'\)", steps):
                    for item in frame.findChildren(QObject):
                        if item.metaObject().className().startswith("C300XEnergy_"):
                            item.setProperty("view", wanted[1])
            QTest.qWait(1500)
            seen: dict[bytes, str] = {}
            for name, page, _steps, view, frame in opened:
                font = next(item.property("font") for item in frame.findChildren(QObject)
                            if item.metaObject().className().startswith("UbuntuLightText"))
                if QFontInfo(font).family() != "Ubuntu":
                    problems.append(f"{name}: the font is {QFontInfo(font).family()}, not Ubuntu")
                capture = frame.grabToImage()
                for _ in range(100):
                    QTest.qWait(20)
                    if not capture.image().isNull():
                        break
                shot = capture.image()
                assert not shot.isNull(), name
                area = SETTINGS_PICTURE if page == "C300XSettings" else WHOLE
                target = output / f"{name}.webp"
                save(shot.copy(*area), target)
                if (twin := seen.setdefault(target.read_bytes(), name)) != name:
                    problems.append(f"{name} shows the same as {twin}")
                QMetaObject.invokeMethod(frame, "closePage")
                view.close()
            problems.extend(messages)
            app.processEvents()
    finally:
        station.ending.set()
        station.shutdown()
        station.server_close()
    return problems + [f"no answer for {path}" for path in sorted(set(station.unknown))]


def save(shot, target: Path) -> None:
    """WebP without any metadata."""

    from PIL import Image
    from PyQt5.QtGui import QImage

    picture = shot.convertToFormat(QImage.Format_RGB888)
    data = picture.constBits().asstring(picture.sizeInBytes())
    Image.frombytes("RGB", (picture.width(), picture.height()), data, "raw", "RGB",
                    picture.bytesPerLine()).save(target, "WEBP", quality=90, method=6)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    problems = render(args.output)
    for problem in problems:
        print(problem, file=sys.stderr)  # noqa: T201
    return 1 if problems else 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
