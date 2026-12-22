"""Check original QtQuick module boundaries which layout mocks cannot prove."""

import re
from pathlib import Path

QML = Path(__file__).resolve().parents[1] / "device_qml"


def _missing_imports(source, module, types):
    if re.search(rf"(?m)^import {re.escape(module)} 1\.0\s*$", source):
        return []
    return [name for name in types if re.search(rf"\b{re.escape(name)}\s*\{{", source)]


def test_import_contract_rejects_components_without_styles():
    source = "import QtQuick 1.1\nimport Components 1.0\nUbuntuLightText {}\n"
    assert _missing_imports(source, "Components.Styles", ["UbuntuLightText"]) == ["UbuntuLightText"]
    assert not _missing_imports("import Components.Styles 1.0\n" + source,
                                "Components.Styles", ["UbuntuLightText"])


def test_all_device_text_components_import_their_stock_module():
    for path in QML.glob("*.qml"):
        source = path.read_text()
        assert not _missing_imports(source, "Components.Styles", ["UbuntuLightText", "UbuntuLightTextInput"]), path.name
