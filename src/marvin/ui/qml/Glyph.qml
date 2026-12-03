import QtQuick
import QtQuick.Controls.impl

Item {
    id: glyph
    property string symbol
    property color color: Theme.muted
    implicitWidth: 20
    implicitHeight: 20
    IconImage {
        anchors.fill: parent
        source: glyph.symbol === "edgpt-emblem" ? Qt.resolvedUrl("../art/edgpt-emblem.svg") : glyph.symbol ? Qt.resolvedUrl("icons/" + glyph.symbol + ".svg") : ""
        mipmap: true
        color: glyph.color
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio)
        sourceSize.height: Math.ceil(height * Screen.devicePixelRatio)
        fillMode: Image.PreserveAspectFit
    }
}
