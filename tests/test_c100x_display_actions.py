"""C100X display actions on host Qt 5."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_bridge_takes_the_agent_ui_listener_from_its_page():
    bridge = (ROOT / "device_qml/c100x/C100XBridge.qml").read_text()
    assert '    property string uiBaseUrl: ""\n' in bridge
    for script in ("c100x_ringer.js", "c100x_presence.js"):
        source = (ROOT / "device_qml/c100x/js" / script).read_text()
        assert "127.0.0.1" not in source and "owner.uiBaseUrl + " in source, script
    # The agent activates the adapter on any UI port.
    api = (ROOT / "native_agent/src/http_c100x_display_api.c").read_text()
    assert "ui_port" not in api and "c100x_display_ui_port_unsupported" not in api


def test_action_survives_a_click_that_unloads_it(tmp_path):
    if importlib.util.find_spec("PyQt5") is None:
        pytest.skip("Optional host PyQt5 absent")
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
             "QML_DISABLE_DISK_CACHE": "1"},
        check=True, timeout=30,
    )


def _exercise_action(work):
    from PyQt5.QtCore import QUrl
    from PyQt5.QtGui import QGuiApplication
    from PyQt5.QtQml import QQmlComponent, QQmlEngine
    from PyQt5.QtTest import QTest

    sys.path.insert(0, str(ROOT / "scripts"))
    import c100x_qml_builder

    app = QGuiApplication([])
    adapter = work / "adapter"
    c100x_qml_builder.build(adapter)
    warnings = []
    engine = QQmlEngine()
    engine.warnings.connect(lambda entries: warnings.extend(entry.toString() for entry in entries))
    component = QQmlComponent(engine)
    document = b"""import QtQuick 2.7
Item {
    id: root
    property QtObject c100xHost: QtObject { property string language: "en" }
    property var order: []
    Loader {
        id: loader
        sourceComponent: C100XAction {
            width: 80; height: 40
            onActionPressed: root.order.push("pressed")
            onActionReleased: root.order.push("released")
            onClicked: { root.order.push("clicked"); loader.active = false }
        }
    }
    function run() { loader.item.activate(); return order.join(",") }
}
"""
    component.setData(document, QUrl.fromLocalFile(str(adapter / "Probe.qml")))
    root = component.create()
    assert root is not None, component.errorString()
    assert root.run() == "pressed,released,clicked"
    QTest.qWait(50)
    assert not warnings, warnings
    app.quit()


if __name__ == "__main__":
    _exercise_action(Path(sys.argv[1]))
