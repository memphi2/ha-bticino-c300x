"""Direct page navigation operates on the existing dashboard snapshot."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_page_navigation_runtime() -> None:
    subprocess.run(
        ["node", str(Path(__file__).parent / "qml/page_navigation.cjs")],
        check=True, capture_output=True, text=True,
    )


def test_bottom_strip_moves_one_column_without_selecting(tmp_path):
    if importlib.util.find_spec("PyQt5") is None:
        pytest.skip("Optional PyQt5 absent")
    source = (Path(__file__).parents[1] / "device_qml/C300XPageNavigation.qml").read_text()
    path = tmp_path / "Bar.qml"
    path.write_text(source.replace("QtQuick 1.1", "QtQuick 2.7").replace(
        "import Components 1.0", "").replace("BeepingMouseArea", "MouseArea"))
    script = """
import sys
from PyQt5.QtCore import QUrl, QPoint, Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtQuick import QQuickView
from PyQt5.QtTest import QTest

app = QGuiApplication([])
view = QQuickView()
view.setSource(QUrl.fromLocalFile(sys.argv[1]))
bar = view.rootObject()
assert bar, view.errors()
bar.setWidth(800)
bar.setProperty("bar", True)
bar.setProperty("columns", 4)
links = [dict(index=i, title=str(i)) for i in range(6)]
bar.setProperty("links", links[:3] + [dict(index=-1, title="More")])
bar.setProperty("extra", links[3:])
bar.setProperty("selectedPage", 0)
events = []
bar.selected.connect(events.append)
view.resize(800, 56)
view.show()
QTest.qWait(50)

def swipe(dx, dy, expected):
    pos = QPoint(380, 24)
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, pos)
    for i in range(1, 6):
        QTest.mouseMove(view, pos + QPoint(dx*i//5, dy*i//5), 10)
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, pos + QPoint(dx, dy))
    QTest.qWait(215)
    assert bar.property("first") == expected
    assert bar.property("stripX") == -200 * expected
    assert not events

swipe(110, 0, 0)
swipe(-34, 0, 0)
swipe(-54, 29, 0)
swipe(-330, 4, 1)
swipe(-55, 0, 2)
swipe(-200, 0, 3)
swipe(-110, 0, 3)
swipe(310, 0, 2)
for x in (100, 500, 700):
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(x, 24))
assert events == [2, 4, -1], events
bar.setProperty("selectedPage", 5)
assert bar.property("first") == 3
bar.setProperty("selectedPage", 0)
QTest.qWait(210)
assert bar.property("first") == 0
"""
    subprocess.run(
        [sys.executable, "-c", script, str(path)], check=True, timeout=20,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
    )
