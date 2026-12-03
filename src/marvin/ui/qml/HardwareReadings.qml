import QtQuick
import QtQuick.Layouts

GridLayout {
    id: readings
    required property var hardware
    required property var volume
    columns: width >= 295 ? 2 : 1
    uniformCellWidths: true
    columnSpacing: 18
    rowSpacing: 14

    Repeater {
        model: ["cpu", "ram", "gpu", "disk"]
        RowLayout {
            id: meter
            required property string modelData
            required property int index
            objectName: "resource-" + modelData
            readonly property bool disk: modelData === "disk"
            readonly property var measurement: disk ? readings.volume?.free : readings.hardware[modelData]
            readonly property var percent: disk ? (readings.volume?.percent == null ? null : 100 - readings.volume.percent) : measurement
            readonly property string title: ["CPU", "RAM", "GPU", "Свободно на диске"][index]
            readonly property string display: measurement == null ? "Нет данных" :
                                              disk ? Theme.diskSize(measurement) : Theme.metric(measurement) + "%"
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignTop
            spacing: 9
            UsageRing {
                glyph: ["cpu","memory","graphics-card","hard-drives"][meter.index]
                value: meter.percent
                ink: Theme.blue
                Layout.preferredWidth: 42
                Layout.preferredHeight: 42
                Accessible.name: meter.title + ", " + meter.display
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1
                Txt { Layout.fillWidth: true; text: meter.title; color: Theme.muted; size: 13 }
                Txt {
                    Layout.fillWidth: true
                    text: meter.display
                    size: meter.measurement == null ? 14 : 21
                    strong: meter.measurement != null
                    color: meter.measurement == null ? Theme.muted : Theme.text
                }
            }
        }
    }
}
