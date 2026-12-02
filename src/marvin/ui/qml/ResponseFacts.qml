import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: facts
    required property var dataBlock
    required property int textSize
    spacing: 6
    readonly property string kind: dataBlock.type
    readonly property color ink: dataBlock.tone === "error" ? Theme.danger : dataBlock.tone === "warning" ? Theme.amber : dataBlock.tone === "success" ? Theme.green : Theme.blue
    GridLayout {
        Layout.fillWidth: true
        visible: facts.kind === "metrics" || facts.kind === "comparison"
        columns: width >= 305 ? 2 : 1
        uniformCellWidths: true
        columnSpacing: 8; rowSpacing: 8
        Repeater {
            model: facts.kind === "metrics" ? facts.dataBlock.items : facts.kind === "comparison" ?
                [{label:facts.dataBlock.label + " · До", value:facts.dataBlock.before, unit:facts.dataBlock.unit},
                 {label:facts.dataBlock.label + " · После", value:facts.dataBlock.after, unit:facts.dataBlock.unit}] : []
            Card {
                required property var modelData
                Layout.fillWidth: true; Layout.fillHeight: true
                color: Theme.raised; pad: 12; spacing: 3
                Txt { Layout.fillWidth: true; text: modelData.label; size: facts.textSize - 1; color: Theme.muted }
                Txt { Layout.fillWidth: true; text: modelData.value + (modelData.unit ? " " + modelData.unit : ""); size: facts.textSize + 7; strong: true }
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        visible: facts.kind === "progress" || facts.kind === "status"
        Glyph { symbol: facts.kind === "progress" ? "arrows-clockwise" : "info"; color: facts.ink }
        Txt { Layout.fillWidth: true; text: facts.dataBlock.label || facts.dataBlock.text || ""; size: facts.textSize; strong: true; color: facts.ink }
        Txt { visible: facts.kind === "progress"; text: (facts.dataBlock.value ?? "") + "%"; size: facts.textSize }
    }
    Bar { Layout.fillWidth: true; visible: facts.kind === "progress"; value: facts.dataBlock.value || 0 }
    Repeater {
        model: facts.kind === "steps" ? facts.dataBlock.items : []
        RowLayout {
            required property var modelData
            Layout.fillWidth: true
            Glyph { symbol: modelData.state === "success" ? "check-circle" : modelData.state === "error" ? "warning" : "clock"; color: modelData.state === "success" ? Theme.green : modelData.state === "error" ? Theme.danger : Theme.blue }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 2
                Txt { Layout.fillWidth: true; text: modelData.label; strong: true; size: facts.textSize }
                Txt { Layout.fillWidth: true; text: ({pending:"Ожидается",running:"Выполняется",success:"Завершено",error:"Ошибка",skipped:"Пропущено"})[modelData.state] + (modelData.detail ? " · " + modelData.detail : ""); size: facts.textSize-1; color: Theme.muted }
            }
        }
    }
}
