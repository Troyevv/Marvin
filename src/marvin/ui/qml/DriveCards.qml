import QtQuick
import QtQuick.Layouts

GridLayout {
    id: drives
    required property var volumes
    required property string selected
    signal choose(string path)
    columns: width < 820 ? 1 : 2
    uniformCellWidths: true
    columnSpacing: 18
    rowSpacing: 18
    Repeater {
        model: drives.volumes.length ? drives.volumes : [{}]
        Card {
            id: disk
            objectName: "choose-drive-" + index
            required property var modelData
            required property int index
            readonly property bool available: !!modelData.path
            readonly property bool chosen: available && drives.selected === modelData.path
            Layout.fillWidth: true
            Layout.minimumHeight: 176
            pad: 24
            spacing: 24
            color: chosen ? "#1b1f29" : Theme.surface
            border.color: chosen || activeFocus ? "#7188c4" : Theme.border
            RowLayout {
                Layout.fillWidth: true
                spacing: 16
                Glyph { symbol: "hard-drives"; color: disk.index === 0 ? "#91aaff" : "#a69aee"; Layout.preferredHeight: 26; Layout.preferredWidth: 26 }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Txt { Layout.fillWidth: true; text: disk.modelData.title || "Накопители"; strong: true; size: 17 }
                    Txt { Layout.fillWidth: true; text: disk.modelData.detail || "Нет сведений о томе"; size: 14; color: Theme.muted }
                }
                Badge { text: disk.chosen ? "Выбран" : disk.modelData.type || "Нет данных"; ink: Theme.muted }
            }
            Bar { Layout.fillWidth: true; value: disk.modelData.percent || 0; ink: disk.index === 0 ? "#91aaff" : "#a69aee" }
            RowLayout {
                Layout.fillWidth: true
                Txt { text: Theme.diskSize(disk.modelData.used) + " занято"; size: 14; Layout.fillWidth: true }
                Txt { text: Theme.diskSize(disk.modelData.free) + " свободно"; size: 14; color: Theme.muted }
            }
            TapHandler { enabled: disk.available; onTapped: drives.choose(disk.modelData.path) }
            activeFocusOnTab: available
            Keys.onReturnPressed: if (available) drives.choose(modelData.path)
            Accessible.role: Accessible.RadioButton
            Accessible.checked: chosen
            Accessible.name: modelData.title || "Нет накопителей"
            Accessible.onPressAction: if (available) drives.choose(modelData.path)
        }
    }
}
