import QtQuick 1.1

Item {
    id: root
    property variant energy: ({})
    property variant agenda: ({})
    property variant leaveHome: ({})
    property variant situations: ({})
    property bool energyVisible: false
    property bool agendaVisible: false
    property bool leaveHomeVisible: false
    property bool situationsVisible: false
    property bool busy: false
    property bool online: true
    signal actionRequested(variant item)
    signal alarmRequested()
    property variant visits: []
    property Item visitLayer
    property alias visitExpanded: gallery.enlarged
    function stepVisit(direction) {
        var next = gallery.first + direction
        if (gallery.enlarged && next >= 0 && next < visits.length) gallery.first = next
    }

    Rectangle {
        id: gallery
        parent: enlarged && root.visitLayer ? root.visitLayer : root
        z: enlarged ? 3 : 0
        color: enlarged ? "black" : "transparent"
        anchors.fill: parent
        visible: root.visits.length > 0
        property int first: 0
        property bool enlarged: false
        property int count: enlarged ? 1 : 4
        onEnlargedChanged: if (!enlarged) first -= first % 4
        property int end: Math.min(first + count, root.visits.length)

        function toggleVisit(selected) {
            // Changing the grid can destroy the delegate that received the tap.
            enlarged = !enlarged
            first = enlarged ? selected : selected - selected % 4
        }

        Connections {
            target: root
            onVisitsChanged: {
                gallery.enlarged = false
                gallery.first = 0
            }
        }
        Grid {
            id: visitGrid
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: gallery.enlarged ? 0 : 56
            anchors.rightMargin: gallery.enlarged ? 0 : 56
            height: parent.height
            columns: gallery.enlarged ? 1 : 2
            spacing: 6
            Repeater {
                model: Math.max(0, gallery.end - gallery.first)
                Rectangle {
                    property variant visit: root.visits[gallery.first + index] || {}
                    width: gallery.enlarged ? visitGrid.width : Math.floor((visitGrid.width - visitGrid.spacing) / 2)
                    height: gallery.enlarged ? visitGrid.height : Math.floor((visitGrid.height - visitGrid.spacing) / 2)
                    color: "#222c35"
                    Image {
                        id: photo
                        anchors.fill: parent
                        anchors.bottomMargin: caption.height
                        source: visit.source || ""
                        cache: false
                        fillMode: Image.PreserveAspectFit
                    }
                    Text {
                        anchors.centerIn: photo
                        visible: photo.status === Image.Null || photo.status === Image.Error
                        text: "-"
                        color: "#c7d0d9"
                        font.pixelSize: 26
                    }
                    Text {
                        id: caption
                        anchors.bottom: parent.bottom
                        width: parent.width
                        height: gallery.enlarged ? 32 : 24
                        color: visit.outcome === "missed" ? "#ffa66b" : visit.outcome === "answered" ? "#58dcb2" : "#6bcaff"
                        font.pixelSize: gallery.enlarged ? 21 : 16
                        verticalAlignment: Text.AlignVCenter
                        textFormat: Text.PlainText
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        text: (visit.label || "") + (visit.date && !(visit.stamped && photo.status === Image.Ready) ? " - " + visit.date : "")
                            + (gallery.enlarged ? "   " + (gallery.first + 1) + " / " + root.visits.length : "")
                    }
                    MouseArea {
                        anchors.fill: parent
                        onClicked: gallery.toggleVisit(gallery.first + index)
                    }
                }
            }
        }
        Repeater {
            model: 2
            Rectangle {
                width: 48
                height: 84
                x: index === 0 ? 0 : gallery.width - width
                anchors.verticalCenter: parent.verticalCenter
                visible: index === 0 ? gallery.first > 0 : gallery.end < root.visits.length
                color: gallery.enlarged ? "#ad344352" : "#344352"
                Text {
                    anchors.centerIn: parent
                    color: "white"
                    font.pixelSize: 32
                    text: index === 0 ? "<" : ">"
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: gallery.first += index === 0 ? -gallery.count : gallery.count
                }
            }
        }
    }
    Loader {
        id: energyLoader
        anchors.fill: parent
        source: root.energyVisible ? "C300XEnergy.qml" : ""
    }
    Binding {
        target: energyLoader.item
        property: "energy"
        value: root.energy
        when: energyLoader.status === Loader.Ready
    }
    Loader {
        id: agendaLoader
        anchors.fill: parent
        source: root.agendaVisible ? "C300XAgenda.qml" : ""
    }
    Binding {
        target: agendaLoader.item
        property: "agenda"
        value: root.agenda
        when: agendaLoader.status === Loader.Ready
    }
    Loader {
        id: leaveHomeLoader
        anchors.fill: parent
        source: root.leaveHomeVisible ? "C300XLeaveHome.qml" : ""
    }
    Binding {
        target: leaveHomeLoader.item
        property: "leaveHome"
        value: root.leaveHome
        when: leaveHomeLoader.status === Loader.Ready
    }
    Binding {
        target: leaveHomeLoader.item
        property: "busy"
        value: root.busy
        when: leaveHomeLoader.status === Loader.Ready
    }
    Binding {
        target: leaveHomeLoader.item
        property: "online"
        value: root.online
        when: leaveHomeLoader.status === Loader.Ready
    }
    Connections {
        target: leaveHomeLoader.item
        onActionRequested: root.actionRequested(item)
        onAlarmRequested: root.alarmRequested()
    }
    Loader {
        id: situationsLoader
        anchors.fill: parent
        source: root.situationsVisible ? "C300XSituations.qml" : ""
    }
    Binding {
        target: situationsLoader.item
        property: "situations"
        value: root.situations
        when: situationsLoader.status === Loader.Ready
    }
}
