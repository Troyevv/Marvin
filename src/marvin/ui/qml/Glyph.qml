import QtQuick
import QtQuick.Controls.impl

Item {
    id: glyph
    property string symbol
    property color color: Theme.muted
    implicitWidth: 20
    implicitHeight: 20
    readonly property bool codexMark: symbol === "codex-branch"
    function assetPath(name) {
        if (!name) return ""
        if (/^pilot-rank-[1-9]$/.test(name)) return "ranks/" + name.slice(6) + ".svg"
        if (name === "edgpt-emblem") return "../art/edgpt-emblem.svg"
        if (name === "codex-branch") name += Theme.warm ? "-covas" : "-marvin"
        return "icons/" + name + ".svg"
    }
    readonly property real rasterScale: codexMark ? Math.max(1, (panel.preferences.scale || 100) / 100) : 1
    IconImage {
        anchors.fill: parent
        source: glyph.symbol ? Qt.resolvedUrl(glyph.assetPath(glyph.symbol)) : ""
        mipmap: true
        color: glyph.codexMark ? "transparent" : glyph.color
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio * glyph.rasterScale)
        sourceSize.height: Math.ceil(height * Screen.devicePixelRatio * glyph.rasterScale)
        fillMode: Image.PreserveAspectFit
    }
}
