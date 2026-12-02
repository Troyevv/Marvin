import QtQuick

Rectangle {
    id: bar
    property real value: 0
    property color ink: Theme.blue
    implicitHeight: 5
    color: "#30333a"
    radius: 3
    Rectangle {
        width: parent.width * Math.max(0, Math.min(1, parent.value / 100))
        Behavior on width { NumberAnimation { duration: Theme.motion(bar); easing.type: Theme.easing } }
        height: parent.height
        radius: 3
        color: parent.ink
    }
}
