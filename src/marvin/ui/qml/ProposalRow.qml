import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: row
    required property string glyph
    required property string title
    required property string summary
    required property string source
    required property string status
    property color accent: Theme.blue
    property double timestamp: 0
    property alias actions: buttons.data
    spacing: 5
    Rectangle { Layout.fillWidth: true; color: Theme.border; implicitHeight: 1 }
    GridLayout {
        Layout.fillWidth: true; columns: row.width > 680 ? 2 : 1; columnSpacing: 12; rowSpacing: 4
        RowLayout {
            Layout.fillWidth: true; spacing: 10
            Glyph { symbol: row.glyph; color: row.accent; Layout.alignment: Qt.AlignTop; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 3
                Txt { Layout.fillWidth: true; text: row.title; strong: true }
                Txt { Layout.fillWidth: true; visible: !!row.summary; text: row.summary }
                Txt { Layout.fillWidth: true; color: Theme.muted; size: 14
                    text: [row.source,row.timestamp ? Theme.observationTime(row.timestamp*1000) : "",row.status].filter(Boolean).join("  ·  ") }
            }
        }
        Flow {
            id: buttons
            Layout.fillWidth: true; Layout.preferredWidth: 240; Layout.preferredHeight: childrenRect.height; spacing: 4
        }
    }
}
