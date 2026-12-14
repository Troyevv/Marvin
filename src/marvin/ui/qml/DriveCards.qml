import QtQuick
import QtQuick.Layouts

GridLayout {
    id: drives
    required property var volumes
    required property string selected
    signal choose(string path)
    columns: width < 800 ? 1 : 2
    uniformCellWidths: true
    columnSpacing: 16
    rowSpacing: 14
    Repeater {
        model: drives.volumes.length ? drives.volumes : [
            {}
        ]
        Card {
            id: disk
            required property var modelData
            required property int index
            readonly property bool available: !!modelData.path
            readonly property bool chosen: available && drives.selected === modelData.path
            readonly property color tint: Theme.diskInk(modelData.percent)
            objectName: "choose-drive-" + index
            Layout.fillWidth: true
            pad: 20
            spacing: 16
            color: chosen ? "#202735" : Theme.surface
            border.color: activeFocus ? Theme.text : chosen ? tint : Theme.border
            RowLayout {
                Layout.fillWidth: true
                spacing: 16
                UsageRing {
                    value: disk.modelData.percent
                    ink: disk.tint
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    Txt {
                        Layout.fillWidth: true
                        text: disk.modelData.title || qsTranslate("DriveCards", "Drives")
                        strong: true
                        size: 20
                    }
                    Txt {
                        Layout.fillWidth: true
                        text: [disk.modelData.detail, Theme.diskWarning(disk.modelData.percent)].filter(Boolean).join(" · ") || qsTranslate("DriveCards", "No volume information")
                        color: Theme.diskWarning(disk.modelData.percent) ? disk.tint : Theme.muted
                        size: 14
                    }
                }
                Glyph {
                    visible: disk.chosen
                    symbol: "check-circle"
                    color: disk.tint
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 16
                Repeater {
                    model: [[qsTranslate("DriveCards", "Used"), disk.modelData.used], [qsTranslate("DriveCards", "Free"), disk.modelData.free], [qsTranslate("DriveCards", "Capacity"), disk.modelData.total]]
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 4
                        Txt {
                            text: modelData[0]
                            size: 13
                            color: Theme.muted
                        }
                        Txt {
                            text: Theme.diskSize(modelData[1])
                            size: 16
                            strong: true
                        }
                    }
                }
            }
            TapHandler {
                enabled: disk.available
                onTapped: drives.choose(disk.modelData.path)
            }
            activeFocusOnTab: available
            Keys.onSpacePressed: if (available)
                drives.choose(modelData.path)
            Keys.onReturnPressed: if (available)
                drives.choose(modelData.path)
            Accessible.role: Accessible.RadioButton
            Accessible.checked: chosen
            Accessible.name: modelData.title || qsTranslate("DriveCards", "No drives")
            Accessible.onPressAction: if (available)
                drives.choose(modelData.path)
        }
    }
}
