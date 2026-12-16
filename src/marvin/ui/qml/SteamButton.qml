import QtQuick

MarvinButton {
    typeSize: 14
    Rectangle {
        visible: parent.selected
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        width: parent.width - 16
        height: 2
        radius: 1
        color: Theme.blue
    }
    implicitHeight: variant === "link" ? 28 : 36
}
