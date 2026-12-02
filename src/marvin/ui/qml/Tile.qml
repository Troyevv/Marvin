import QtQuick

Rectangle {
    property string glyph
    property color ink: Theme.blue
    implicitWidth: 42
    implicitHeight: 42
    radius: 9
    color: Qt.rgba(ink.r, ink.g, ink.b, .10)
    Glyph {
        anchors.centerIn: parent
        width: parent.width * .58
        height: width
        symbol: glyph
        color: ink
    }
}
