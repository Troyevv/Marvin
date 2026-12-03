import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

Rectangle {
    id: tile
    required property string category
    required property var entry
    property bool stale: false
    property date clock
    readonly property color ink: Categories.colors[category] || Theme.blue
    readonly property string stateLabel: !entry ? "Нет сведений" : entry.availability === "unavailable" ? "Недоступно" : !entry.observed_at ? "Время неизвестно" : stale || entry.availability === "last_known" || clock.getTime() - Date.parse(entry.observed_at) > (entry.fresh_for_seconds ?? 3600) * 1000 ? "Устарело" : "В сводке"
    implicitWidth: 165
    implicitHeight: Math.max(100, contents.implicitHeight + 28)
    radius: 9
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .27))
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop {
            position: 0
            color: Qt.tint(Theme.surface, Qt.rgba(tile.ink.r, tile.ink.g, tile.ink.b, tile.entry ? .14 : .075))
        }
        GradientStop {
            position: 1
            color: Qt.tint(Theme.surface, Qt.rgba(tile.ink.r, tile.ink.g, tile.ink.b, .045))
        }
    }
    Image {
        anchors.right: parent.right
        anchors.rightMargin: 5
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(tile.width * .34, 100)
        height: width * 2 / 3
        source: Qt.resolvedUrl("icons/dot-source-" + tile.category + ".svg")
        fillMode: Image.PreserveAspectFit
        sourceSize: Qt.size(width * Screen.devicePixelRatio * 2, height * Screen.devicePixelRatio * 2)
        mipmap: true
        opacity: tile.entry ? .98 : .72
    }
    ColumnLayout {
        id: contents
        anchors.left: parent.left
        anchors.leftMargin: 14
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - Math.min(parent.width * .34, 100) - 22
        spacing: 7
        Txt {
            Layout.fillWidth: true
            text: Categories.labels[tile.category]
            size: 17
            strong: true
        }
        Txt {
            Layout.fillWidth: true
            text: tile.stateLabel
            color: tile.entry ? tile.ink : Theme.muted
            size: 14
        }
    }
}
