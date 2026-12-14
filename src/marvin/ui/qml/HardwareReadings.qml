import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: readings
    required property var hardware
    readonly property var volumes: (hardware.disks || []).slice().sort((a,b) => Number(!!b.system) - Number(!!a.system))
    readonly property int warningPercent: 90
    spacing: 10

    function percentLabel(value) {
        const n = Math.floor(value * 10) / 10
        return n.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", Number.isInteger(n) ? 0 : 1) + "%"
    }

    GridLayout {
        Layout.fillWidth: true
        columns: 3
        uniformCellWidths: true
        columnSpacing: 8
        Repeater {
            model: ["cpu", "ram", "gpu"]
            ColumnLayout {
                id: meter
                required property string modelData
                required property int index
                objectName: "resource-" + modelData
                readonly property var percent: readings.hardware[modelData]
                readonly property bool critical: percent != null && percent >= readings.warningPercent
                readonly property string display: percent == null ? qsTranslate("HardwareReadings", "No data") : readings.percentLabel(percent)
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                spacing: 3
                UsageRing {
                    objectName: "resource-icon-" + meter.modelData
                    Layout.alignment: Qt.AlignHCenter
                    glyph: ["cpu","memory","graphics-card"][meter.index]
                    value: meter.percent
                    ink: meter.critical ? Theme.danger : Theme.blue
                    Layout.preferredWidth: 60
                    Layout.preferredHeight: 60
                    Accessible.name: meter.modelData.toUpperCase() + ", " + meter.display
                }
                Txt {
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
                    text: meter.modelData.toUpperCase(); size: 13; color: Theme.muted
                }
                Txt {
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: meter.display
                    size: meter.percent == null ? 14 : 22
                    strong: meter.percent != null
                    color: meter.critical ? Theme.danger : meter.percent == null ? Theme.muted : Theme.text
                }
                StatusLabel {
                    visible: meter.critical; Layout.alignment: Qt.AlignHCenter; Layout.maximumWidth: meter.width
                    glyph: "warning"; label: qsTranslate("HardwareReadings", "High load"); ink: Theme.danger
                }
            }
        }
    }

    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    RowLayout {
        Layout.fillWidth: true; spacing: 7
        Txt { text: qsTranslate("HardwareReadings", "Disks"); strong: true }
        Badge { visible: readings.hardware.disks != null; text: String(readings.volumes.length) }
        Item { Layout.fillWidth: true }
        StatusLabel {
            visible: !!readings.hardware.disksMeasuredAt
            glyph: "clock"; label: Theme.observationTime(readings.hardware.disksMeasuredAt*1000)
        }
    }
    Txt { visible: !readings.volumes.length; text: qsTranslate("HardwareReadings", "No disk data"); color: Theme.muted }
    GridLayout {
        id: volumeList
        Layout.fillWidth: true
        columns: width >= 585 ? 2 : 1
        uniformCellWidths: true
        rowSpacing: 9
        columnSpacing: 18
        Repeater {
            model: readings.volumes
            RowLayout {
                id: volume
                required property var modelData
                objectName: "volume-" + (modelData.path || "")
                readonly property var percent: modelData.percent
                readonly property bool critical: percent != null && percent >= readings.warningPercent
                readonly property string title: [modelData.path,modelData.label].filter(Boolean).join("  ") || qsTranslate("HardwareReadings", "Local volume")
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 8
                Glyph {
                    symbol: "hard-drives"; color: volume.critical ? Theme.danger : Theme.blue
                    Layout.preferredWidth: 32; Layout.preferredHeight: 32
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 3
                    RowLayout {
                        Layout.fillWidth: true
                        Txt { Layout.fillWidth: true; text: volume.title; strong: true; size: 15 }
                        Badge { visible: !!volume.modelData.system; text: qsTranslate("HardwareReadings", "System"); ink: Theme.blue }
                    }
                    Bar {
                        objectName: "usage-" + (volume.modelData.path || "")
                        Layout.fillWidth: true; implicitHeight: 7
                        value: volume.percent ?? 0; ink: volume.critical ? Theme.danger : Theme.blue
                        Accessible.role: Accessible.Indicator
                        Accessible.name: volume.percent == null ? qsTranslate("HardwareReadings", "Usage unknown") : qsTranslate("HardwareReadings", "Used ") + readings.percentLabel(volume.percent)
                    }
                    Flow {
                        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 8
                        Txt { text: volume.modelData.free == null ? qsTranslate("HardwareReadings", "Free space unknown") : Theme.diskSize(volume.modelData.free) + qsTranslate("HardwareReadings", " free"); size: 14 }
                        Txt { text: volume.percent == null ? qsTranslate("HardwareReadings", "Usage unknown") : readings.percentLabel(volume.percent) + qsTranslate("HardwareReadings", " used"); color: volume.critical ? Theme.danger : Theme.muted; size: 14 }
                    }
                    StatusLabel { visible: volume.critical; glyph: "warning"; label: qsTranslate("HardwareReadings", "Low space"); ink: Theme.danger }
                }
            }
        }
    }
}
