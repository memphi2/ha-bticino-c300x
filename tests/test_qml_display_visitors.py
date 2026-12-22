"""Exercise the gallery and taps offscreen, without loading station files."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_visits_paging_and_enlargement():
    if importlib.util.find_spec("PyQt5") is None:
        pytest.skip("Optional PyQt5 absent")
    path = Path(__file__).resolve().parents[1] / "device_qml/C300XOptionalPages.qml"
    script = """
import sys
from pathlib import Path
from PyQt5.QtCore import QUrl, QPoint, Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtQml import QQmlComponent
from PyQt5.QtQuick import QQuickView
from PyQt5.QtTest import QTest

app = QGuiApplication([])
view = QQuickView()
component = QQmlComponent(view.engine())
source = Path(sys.argv[1]).read_bytes().replace(b"QtQuick 1.1", b"QtQuick 2.7")
component.setData(source, QUrl.fromLocalFile(sys.argv[1]))
page = component.create()
assert page, component.errors()
page.setParentItem(view.contentItem())
page.setWidth(720)
page.setHeight(300)
view.resize(720,300)
view.show()
gallery = page.childItems()[0]
rows = [dict(label=str(i), source="") for i in range(5)]
page.setProperty("visits", rows)
QTest.qWait(40)
def click(x,y):
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(x,y))
    QTest.qWait(20)
assert gallery.property("end")==4
click(500,225)
assert gallery.property("first")==3 and gallery.property("enlarged")
click(700,150)
assert gallery.property("first")==4
click(300,100)
assert not gallery.property("enlarged") and gallery.property("first")==4
click(20,150)
assert gallery.property("first")==0
click(100,50)
page.setProperty("visits", [])
assert not gallery.property("enlarged") and not gallery.isVisible()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(path)], timeout=15, capture_output=True, text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
    )
    assert result.returncode == 0, result.stderr
