import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: row
    required property string glyph
    required property string title
    required property string summary
    required property string source
    required property string status
    property string stateCode: ""
    property color accent: Theme.blue
    property double timestamp: 0
    readonly property bool sideBySide: width >= 740
    readonly property real actionWidth: Math.min(440, Math.round(width * .43))
    property alias actions: buttons.data
    spacing: 5
    Rectangle { Layout.fillWidth: true; color: Theme.border; implicitHeight: 1 }
    GridLayout {
        Layout.fillWidth: true; columns: row.sideBySide ? 2 : 1; columnSpacing: 12; rowSpacing: 4
        RowLayout {
            Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.alignment: Qt.AlignTop; spacing: 10
            Glyph { symbol: row.glyph; color: row.accent; Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 3
                Txt { Layout.fillWidth: true; text: row.title; strong: true }
                Txt { Layout.fillWidth: true; visible: !!row.summary; text: row.summary }
                Flow {
                    Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
                    Badge { text: row.status; ink: Theme.stateInk(row.stateCode) }
                    Txt { height: 25; text: row.source; size: 13; color: Theme.muted }
                    Txt { height: 25; visible: row.timestamp > 0; text: Theme.observationTime(row.timestamp*1000); size: 13; color: Theme.muted }
                }
            }
        }
        Flow {
            id: buttons
            Layout.fillWidth: !row.sideBySide
            Layout.preferredWidth: row.sideBySide ? row.actionWidth : 1
            Layout.minimumWidth: row.sideBySide ? row.actionWidth : 0
            Layout.maximumWidth: row.sideBySide ? row.actionWidth : Infinity
            Layout.leftMargin: row.sideBySide ? 0 : 34
            Layout.alignment: Qt.AlignLeft | Qt.AlignTop
            Layout.preferredHeight: implicitHeight
            spacing: 5
        }
    }
}
