import QtQuick
import QtQuick.Layouts

GridLayout {
    id: drives
    required property var volumes
    required property string selected
    signal choose(string path)
    columns: width < 820 ? 1 : 2
    uniformCellWidths: true
    columnSpacing: 18; rowSpacing: 18
    Repeater {
        model: drives.volumes
        Card {
            id: disk
            required property var modelData
            Layout.fillWidth: true
            Layout.minimumHeight: 176
            pad: 23
            readonly property bool chosen: drives.selected === modelData.path
            color: chosen ? "#202532" : Theme.surface
            border.color: chosen ? "#6578a4" : Theme.border
            RowLayout {
                Layout.fillWidth: true
                Tile { glyph: "hard-drives" }
                ColumnLayout {
                    Layout.fillWidth: true
                    Txt { text: modelData.title; strong: true; size: 17 }
                    Txt { text: modelData.detail || ""; size: 14; color: Theme.muted }
                }
                Badge { visible: disk.chosen; text: "Выбран" }
            }
            Bar { Layout.fillWidth: true; value: modelData.percent || 0 }
            Txt { Layout.fillWidth: true; text: modelData.foot || ""; color: Theme.muted; size: 14 }
            TapHandler { onTapped: drives.choose(modelData.path) }
            activeFocusOnTab: true
            Keys.onReturnPressed: drives.choose(modelData.path)
            Accessible.role: Accessible.RadioButton
            Accessible.checked: chosen
            Accessible.name: modelData.title || ""
            Accessible.onPressAction: drives.choose(modelData.path)
        }
    }
    Notice { Layout.fillWidth: true; visible: !drives.volumes.length; message: "Локальные накопители · нет данных" }
}
