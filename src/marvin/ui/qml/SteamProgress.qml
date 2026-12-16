import QtQuick
import QtQuick.Layouts

Rectangle {
    id: progress
    property var earned
    property var total
    readonly property bool known: earned != null && total > 0
    visible: known
    Layout.fillWidth: true
    implicitHeight: 5
    radius: height / 2
    color: Qt.alpha(Theme.muted, .2)
    Rectangle {
        width: progress.known ? parent.width * Math.min(1, progress.earned / progress.total) : 0
        height: parent.height
        radius: parent.radius
        color: progress.earned === progress.total ? Theme.green : Theme.blue
    }
}
