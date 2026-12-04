import QtQuick
import QtQuick.Controls.impl

Item {
    id: glyph
    property string symbol
    property color color: Theme.muted
    implicitWidth: 20
    implicitHeight: 20
    readonly property bool pilotRank: /^pilot-rank-[1-9]$/.test(symbol)
    readonly property bool codexMark: symbol === "codex-branch"
    readonly property string asset: codexMark ? symbol + (Theme.warm ? "-covas" : "-marvin") : symbol
    readonly property real rasterScale: codexMark ? Math.max(1, (panel.preferences.scale || 100) / 100) : 1
    IconImage {
        anchors.fill: parent
        source: glyph.pilotRank ? Qt.resolvedUrl("ranks/" + glyph.symbol.slice(6) + ".svg") :
                glyph.symbol === "edgpt-emblem" ? Qt.resolvedUrl("../art/edgpt-emblem.svg") : glyph.asset ? Qt.resolvedUrl("icons/" + glyph.asset + ".svg") : ""
        mipmap: true
        color: glyph.codexMark ? "transparent" : glyph.color
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio * glyph.rasterScale)
        sourceSize.height: Math.ceil(height * Screen.devicePixelRatio * glyph.rasterScale)
        fillMode: Image.PreserveAspectFit
    }
}
