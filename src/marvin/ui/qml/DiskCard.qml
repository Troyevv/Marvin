import QtQuick
import QtQuick.Layouts

Card {
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: "Накопители"
            size: 17
            strong: true
            Layout.fillWidth: true
        }
        Glyph {
            symbol: "hard-drives"
        }
    }
    Repeater {
        model: panel.hardware.disks || []
        ColumnLayout {
            required property var modelData
            Layout.fillWidth: true
            spacing: 6
            Pair {
                Layout.fillWidth: true
                label: modelData.path + "   " + modelData.type
                value: Theme.gb(modelData.used) + " / " + Theme.gb(modelData.total) + " ГБ"
            }
            Bar {
                Layout.fillWidth: true
                value: modelData.percent
            }
            Txt {
                text: Theme.gb(modelData.free) + " ГБ свободно"
                size: 13
                color: Theme.muted
            }
        }
    }
    Txt {
        visible: !(panel.hardware.disks || []).length
        text: "Нет данных о локальных накопителях"
        color: Theme.muted
    }
}
