import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

AbstractButton {
    id: report
    required property var modelData
    objectName: "dotReport-" + modelData.key
    readonly property string category: ({games:"edgpt", development:"projects"})[modelData.category] || modelData.category || ""
    readonly property color accent: Categories.colors[category] || Theme.blue
    readonly property color statusInk: {
        if (["displayed", "delivered", "answered"].includes(modelData.state)) return Theme.green
        if (modelData.state === "stored") return Theme.blue
        if (["queued", "deferred", "expired"].includes(modelData.state)) return Theme.amber
        return Theme.stateInk(modelData.state)
    }
    readonly property string statusGlyph: ({displayed:"check-circle", delivered:"check-circle",
        stored:"archive", queued:"clock", expired:"timer", failed:"warning", deferred:"clock",
        dismissed:"check"})[modelData.state] || "flag"

    padding: 10
    implicitHeight: contentItem.implicitHeight + 2 * padding
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: modelData.title + ", " + modelData.status
    Accessible.description: [modelData.detail, modelData.source, Theme.observationTime(modelData.at*1000)].join(", ")
    Keys.onReturnPressed: click()
    Keys.onEnterPressed: click()
    HoverHandler { cursorShape: Qt.PointingHandCursor }
    background: Rectangle {
        radius: 8
        color: report.down ? Theme.pressed : report.hovered ? Theme.hover : Qt.tint(Theme.surface, Qt.rgba(report.accent.r,report.accent.g,report.accent.b,.045))
        border.color: report.visualFocus ? Theme.blue : Theme.border
    }
    contentItem: ColumnLayout {
        spacing: 6
        RowLayout {
            Layout.fillWidth: true; spacing: 9
            Tile {
                glyph: Categories.icons[report.category] || (report.modelData.discovery ? "flag" : report.modelData.briefing ? "book-open" : "chat-text")
                ink: report.accent; implicitHeight: 34; implicitWidth: 34
                Layout.alignment: Qt.AlignTop
            }
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Txt { Layout.fillWidth: true; Layout.minimumWidth: 0; text: report.modelData.title; strong: true; size: 15; maximumLineCount: 2; elide: Text.ElideRight }
                    Row {
                        spacing: 4
                        Glyph { anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; symbol: "clock"; color: Theme.muted }
                        Txt { size: 12; color: Theme.muted; text: Theme.observationTime(report.modelData.at*1000) }
                    }
                }
                Txt { visible: !!text; Layout.fillWidth: true; text: report.modelData.detail; size: 13; color: Theme.muted; maximumLineCount: 2; elide: Text.ElideRight }
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 7
            Glyph { Layout.preferredHeight: 13; Layout.preferredWidth: 13; symbol: "link"; color: Theme.muted }
            Txt {
                Layout.fillWidth: true; Layout.minimumWidth: 0; size: 12; color: Theme.muted
                text: report.modelData.source; maximumLineCount: 2; elide: Text.ElideRight
            }
            Rectangle {
                implicitHeight: 23; implicitWidth: delivery.implicitWidth + 12; radius: 5
                color: Qt.rgba(report.statusInk.r,report.statusInk.g,report.statusInk.b,.12)
                Row {
                    id: delivery
                    anchors.centerIn: parent; spacing: 4
                    Glyph { anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; symbol: report.statusGlyph; color: report.statusInk }
                    Txt { size: 12; strong: true; color: report.statusInk; text: report.modelData.status }
                }
            }
        }
    }
}
