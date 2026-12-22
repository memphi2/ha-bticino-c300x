"""Self-written stand-ins for the station's display pages and start script.

The display patch knows an original page by its SHA-256 and works at line
numbers kept with that hash. A stand-in marks its lines with ``@name`` at the
end; `page_table` turns the marks into the table the patch script reads
(C300X_QML_PAGE_TABLE). Everything in the stand-ins is written for the tests.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

_MARK = re.compile(r"\s+@([a-z_]+)$")


def _page(marked: str) -> tuple[str, dict[str, list[int]]]:
    lines, places = [], {}
    for number, line in enumerate(marked.split("\n"), 1):
        match = _MARK.search(line)
        if match:
            places.setdefault(match.group(1), []).append(number)
            line = line[:match.start()]
        lines.append(line)
    return "\n".join(lines), places


MAIN_APP, _MAIN_APP_AT = _page("""import QtQuick 1.1  @imports
Item {  @root
    // stand-in main page
    property variant pages: [
            startPage,
            noteStandIn,  @memo_page
            lastPage,
    ]

    PageLoader {  @settings_loader
        id: lastStandIn
        sourceUrl: "StandInSettings.qml"
    }
}
""")
HOME_PAGE, _HOME_PAGE_AT = _page("""import QtQuick 1.1

Page {  @imports_before
    id: page  @page_id

    property bool compactClock: standInLinks.count > 0  @small_clock

    function aboutToShow() {
        originalHomeSetup()
    }

    Item {
        id: standInHolder

        function standInTotal() {
            return standInCount()
                    + 2  @count_sum
        }

        Flow {
            flow: Flow.TopToBottom  @holder_flow

            BasicButton {
                objectName: "firstButton"
                style: StandInStyle {
                    notificationsCount: standInMessages  @unread_messages
                }
            }

            BasicButton {
                objectName: "secondButton"
                style: StandInStyle {
                    notificationsCount: standInMemos  @unread_memos
                }
            }

            Item {
                visible: standInCount() === 5  @five
            }

            BasicButton {
                objectName: "lastButton"
                onTouched: openStandInSettings()
            }  @settings_end
        }
    }
}
""")
MEMO_PAGE, _MEMO_PAGE_AT = _page("""import QtQuick 1.1
import "js/standin.js" as StandIn  @imports

GridPage {
    id: page
    function openStandIn() {
        originalMemoOpen()
    }

    topMargin: 40  @top_margin
}
""")
CALL_BLOCK_POPUP, _CALL_BLOCK_POPUP_AT = _page("""import QtQuick 1.1

Item {
    property string message: qsTr("Stand-in forwarding note") + trsl.empty  @message
    function choose(action) {
        standInChoice(action)
    }
    property variant choices: [
        //{text: "stand-in choice kept out by the station"},  @button
    ]
}
""")
EVENT_MANAGER, _EVENT_MANAGER_AT = _page("""import QtQuick 1.1

Item {  @root

    Connections {
        target: firstSource
        onFirstArrived: {  @calls
            firstIncoming()
        }
        onFirstKind: {  @calls
            firstTypeChanged()
        }
        onFirstTaken: {  @calls
            firstAnswered()
        }
        onFirstOver: {  @call_end
            firstEnded()
        }
    }

    Connections {
        target: secondSource
        onSecondArrived: {  @calls
            secondIncoming()
        }
        onSecondTaken: {  @calls
            secondAnswered()
        }
        onSecondBegun: {  @calls
            secondStarted()
        }
        onSecondOver: {  @call_end
            secondEnded()
        }
    }

    Connections {
        target: thirdSource
        onToneBegun: {  @ring_start
            ringStarted()
        }
        onToneOver: {  @ring_end
            ringFinished()
        }
        onLit: {  @screen_on
            screenShown()
        }
        onDown: {  @keys
            standInKeyDown()  @star_down
        }
        onUp: {  @keys
            standInKeyUp()  @star_up
        }
    }
}
""")
# As EVENT_MANAGER, for a station whose key does nothing the patch hooks.
EVENT_MANAGER_WITHOUT_STAR, _EVENT_MANAGER_WITHOUT_STAR_AT = _page("""import QtQuick 1.1

Item {  @root

    Connections {
        target: onlySource
        onFirstArrived: {  @calls
            firstIncoming()
        }
        onFirstOver: {  @call_end
            firstEnded()
        }
        onToneBegun: {  @ring_start
            ringStarted()
        }
        onToneOver: {  @ring_end
            ringFinished()
        }
        onLit: {  @screen_on
            screenShown()
        }
        onDown: {  @keys
            standInKeyDown()
        }
        onUp: {  @keys
            standInKeyUp()
        }
    }
}
""")
GENERAL_SETTINGS = """import QtQuick 1.1

Item {
    BasicButton { checked: standInTone; onTouched: standInTone = checked }
}
"""
SETTINGS, _SETTINGS_AT = _page("""import QtQuick 1.1
Page {
    function standInScreenOff() {  @screen_off
    }
    function aboutToShow() {  @show
    }
    Column {
        id: column
        spacing: 6  @spacing
    }
    ExclusiveGroup {  @group
        id: menuGroup
    }
    property variant tabs: [
                firstStandInTab,
                lastStandInTab  @last_tab
    ]
}
""")
# The start script of a Qt 4 station and of a Qt 5 one.
START_SCRIPT, _START_SCRIPT_AT = _page("""#!/bin/sh
cd /stand-in
./bin/gui/BtClass &  @start
wait  @wait
""")

PAGES: dict[str, tuple[str, dict[str, list[int]]]] = {
    "MainApp.qml": (MAIN_APP, _MAIN_APP_AT),
    "HomePage.qml": (HOME_PAGE, _HOME_PAGE_AT),
    "MemoPage.qml": (MEMO_PAGE, _MEMO_PAGE_AT),
    "Components/Settings/CallBlockPopup.qml": (CALL_BLOCK_POPUP, _CALL_BLOCK_POPUP_AT),
    "EventManager.qml": (EVENT_MANAGER, _EVENT_MANAGER_AT),
    "Settings.qml": (SETTINGS, _SETTINGS_AT),
    "BtClass_qws": (START_SCRIPT, _START_SCRIPT_AT),
}


def table_row(name: str, text: str | bytes, places: dict[str, list[int]]) -> str:
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    fields = " ".join(f"{key}={','.join(map(str, lines))}" for key, lines in places.items())
    return f"{hashlib.sha256(data).hexdigest()} {name} {fields}"


def marked_row(name: str, marked: str) -> tuple[str, str]:
    """A stand-in written with marks: its text and its table row."""
    text, places = _page(marked)
    return text, table_row(name, text, places)


def page_table(*extra_rows: str) -> str:
    rows = [table_row(name, text, places) for name, (text, places) in PAGES.items()]
    rows.append(table_row("EventManager.qml", EVENT_MANAGER_WITHOUT_STAR, _EVENT_MANAGER_WITHOUT_STAR_AT))
    return "\n".join([*rows, *extra_rows]) + "\n"


def write_page_table(folder: Path, *extra_rows: str) -> Path:
    path = folder / "stand-in-page-table"
    path.write_text(page_table(*extra_rows), encoding="utf-8")
    return path
