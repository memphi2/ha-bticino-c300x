import QtQuick 1.1
import Components 1.0

Item {
    id: navigation
    property variant links: []
    property variant extra: []
    property bool bar: false
    property int current: -2
    property int selectedPage: -1
    property int columns: 2
    property int spacing: bar ? 0 : 10
    property real pitch: (width + spacing) / Math.max(1, columns)
    property int lastOffset: bar && extra && links && links.length === 4 ? extra.length : 0
    property bool sliding: lastOffset > 0
    property int first: 0
    property real shift: 0
    property variant entries: sliding ? links.slice(0, 3).concat(extra, [links[3]]) : links
    signal selected(int pageIndex)
    implicitHeight: bar ? 56 : Math.max(0, Math.ceil(links.length / columns) * 62 - spacing)
    clip: bar

    function followPage() {
        if (!lastOffset || selectedPage < 0) first = 0
        else
            first = Math.max(0, Math.min(navigation.lastOffset, Math.max(selectedPage - 2, Math.min(selectedPage, first))))
    }
    onSelectedPageChanged: followPage()
    onLastOffsetChanged: followPage()
    onVisibleChanged: if (visible) followPage()

    property real stripX: -first * pitch + shift
    Behavior on stripX {
        enabled: navigation.sliding && !drag.pressed
        NumberAnimation { duration: 165; easing.type: Easing.OutQuad }
    }

    Repeater {
        model: navigation.entries.length
        Item {
            property variant link: navigation.entries[index] || ({})
            property bool more: navigation.sliding && link.index === -1
            z: more ? 1 : 0
            x: more ? navigation.pitch * 3 : navigation.bar ? navigation.pitch * index + navigation.stripX :
               navigation.pitch * (index % navigation.columns)
            y: navigation.bar ? 0 : Math.floor(index / navigation.columns) * 62
            property bool active: link.index === (navigation.sliding && navigation.selectedPage >= 0 ? navigation.selectedPage : navigation.current)
            width: navigation.pitch - navigation.spacing
            height: navigation.bar ? 56 : 52
            Image {
                anchors.fill: parent
                visible: !navigation.bar
                source: navigation.bar ? "" : button.pressed ? "images/first_configuration/list_btn_p.svg" : "images/first_configuration/list_btn.svg"
                fillMode: Image.Stretch
            }
            Rectangle {
                anchors.fill: parent
                visible: navigation.bar
                color: "#080c24"
                opacity: parent.more ? 1 : button.pressed ? 0.95 : 0.76
            }
            Rectangle {
                visible: navigation.bar && active
                anchors.bottom: parent.bottom
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width / 2
                height: 3
                color: "#ffd24a"
            }
            Text {
                anchors.fill: parent
                anchors.margins: navigation.bar ? 6 : 8
                text: link.title || ""
                textFormat: Text.PlainText
                font.family: "Ubuntu"
                font.pixelSize: navigation.bar ? 17 : 16
                color: active ? "#ffd24a" : "white"
                wrapMode: Text.Wrap
                maximumLineCount: 2
                elide: Text.ElideRight
                horizontalAlignment: navigation.bar ? Text.AlignHCenter : Text.AlignLeft
                verticalAlignment: Text.AlignVCenter
            }
            BeepingMouseArea {
                id: button
                anchors.fill: parent
                enabled: !navigation.sliding
                onClicked: navigation.selected(navigation.links[index].index)
            }
        }
    }
    MouseArea {
        id: drag
        z: 2
        anchors.fill: parent
        enabled: navigation.sliding
        property real startX
        property real startY
        property bool moved
        onPressed: {
            startX = mouse.x
            startY = mouse.y
            moved = false
        }
        onPositionChanged: {
            if (!drag.pressed) return
            var dx = mouse.x - startX
            var dy = mouse.y - startY
            if (Math.abs(dx) > 12 || Math.abs(dy) > 12) moved = true
            if (!moved || Math.abs(dx) <= 2 * Math.abs(dy)) return
            shift = Math.min(first ? pitch : 0, Math.max(first < navigation.lastOffset ? -pitch : 0, dx))
        }
        onCanceled: shift = 0
        onReleased: {
            var dx = mouse.x - startX
            var dy = mouse.y - startY
            if (Math.abs(dx) >= pitch / 4 && Math.abs(dx) > 2 * Math.abs(dy)) {
                first = Math.min(navigation.lastOffset, Math.max(0, first + (dx < 0 ? 1 : -1)))
            } else if (!moved && Math.abs(dx) <= 12 && Math.abs(dy) <= 12) {
                var slot = Math.floor(startX / pitch)
                if (slot >= 0 && slot < 4) navigation.selected(slot === 3 ? -1 : first + slot)
            }
            shift = 0
        }
    }
}
