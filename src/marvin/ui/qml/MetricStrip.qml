import QtQuick
import QtQuick.Layouts

GridLayout {
    id: strip
    property bool prominent: false
    required property var metrics
    objectName: "metricStrip"
    columns: width < 235 ? 1 : metrics.length || 1
    columnSpacing: 10
    rowSpacing: 6
    uniformCellWidths: true

    Repeater {
        model: strip.metrics
        ColumnLayout {
            required property var modelData
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignTop
            spacing: 1
            RowLayout {
                spacing: 6
                Glyph {
                    symbol: modelData.icon
                    color: Theme.blue
                    Layout.preferredWidth: strip.prominent ? 22 : 16
                    Layout.preferredHeight: strip.prominent ? 22 : 16
                }
                Txt {
                    objectName: "metricValue-" + modelData.icon
                    text: String(modelData.value ?? "—")
                    strong: true
                    size: strip.prominent ? 28 : 22
                }
            }
            Txt {
                Layout.fillWidth: true
                text: modelData.label
                color: Theme.muted
                size: 13
            }
        }
    }
}
