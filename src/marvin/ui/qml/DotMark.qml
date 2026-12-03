import QtQuick

Item {
    implicitWidth: 48
    implicitHeight: 48
    Accessible.role: Accessible.Graphic
    Accessible.name: "Dot"
    Image {
        anchors.fill: parent
        source: Qt.resolvedUrl("icons/dot-companion.svg")
        fillMode: Image.PreserveAspectFit
        sourceSize: Qt.size(Math.ceil(width * Screen.devicePixelRatio * 1.5), Math.ceil(height * Screen.devicePixelRatio * 1.5))
        mipmap: true
    }
}
