import QtQuick

Rectangle {
    property alias text: label.text
    property color ink: Theme.muted
    implicitWidth: label.implicitWidth + 16
    implicitHeight: 25
    radius: 5
    color: Qt.rgba(ink.r, ink.g, ink.b, .1)
    Txt {
        id: label
        anchors.centerIn: parent
        size: 13
        color: ink
    }
}
