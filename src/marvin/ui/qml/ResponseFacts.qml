import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: facts
    required property var dataBlock
    required property int textSize
    property real entrance: 1
    spacing: 6
    readonly property string kind: dataBlock.type
    readonly property color ink: dataBlock.tone === "error" ? Theme.danger : dataBlock.tone === "warning" ? Theme.amber : dataBlock.tone === "success" ? Theme.green : Theme.blue
    GridLayout {
        Layout.fillWidth: true
        visible: facts.kind === "metrics" || facts.kind === "comparison"
        columns: width >= 565 && facts.kind === "metrics" && (facts.dataBlock.items?.length || 0) >= 3 ? 3 : width >= 305 ? 2 : 1
        uniformCellWidths: true
        columnSpacing: 8; rowSpacing: 8
        Repeater {
            id: metrics
            model: entries.length
            readonly property var entries: facts.kind === "metrics" ? facts.dataBlock.items : facts.kind === "comparison" ?
                [{label:facts.dataBlock.label + qsTranslate("ResponseFacts", " · Before"), value:facts.dataBlock.before, unit:facts.dataBlock.unit},
                 {label:facts.dataBlock.label + qsTranslate("ResponseFacts", " · After"), value:facts.dataBlock.after, unit:facts.dataBlock.unit}] : []
            ColumnLayout {
                id: metric
                required property int index
                readonly property var modelData: metrics.entries[index] || ({})
                readonly property real exposure: Math.max(0, Math.min(1, facts.entrance * 1.45 - .45 * index / Math.max(1, metrics.count - 1)))
                opacity: exposure
                transform: Translate { y: 5 * (1 - metric.exposure) }
                readonly property bool numeric: typeof modelData.value === "number"
                property real amount: numeric ? modelData.value : 0
                property bool initialized: false
                Component.onCompleted: initialized = true
                Behavior on amount { enabled: metric.initialized && metric.numeric; NumberAnimation { duration: Theme.motion(metric); easing.type: Theme.easing } }
                Layout.fillWidth: true; Layout.fillHeight: true
                spacing: 4
                Txt { Layout.fillWidth: true; text: modelData.label; size: facts.textSize - 1; color: Theme.muted }
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Txt { Layout.maximumWidth: Math.max(70,metric.width-unitLabel.implicitWidth-6); text: metric.numeric ? panel.formatNumber(metric.amount, metric.amount===metric.modelData.value ? 15 : 4) : String(metric.modelData.value ?? "");
                        size: facts.textSize + (facts.kind==="metrics" ? 17 : 10); font.letterSpacing: -.8; strong:true; color: metric.index===0 && facts.kind==="metrics" ? Theme.blue : Theme.text }
                    Txt { id: unitLabel; Layout.alignment:Qt.AlignBaseline; text:metric.modelData.unit || ""; size:facts.textSize-1; color:Theme.muted }
                    Item { Layout.fillWidth:true }
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        visible: facts.kind === "progress" || facts.kind === "status"
        Glyph { symbol: facts.kind === "progress" ? "arrows-clockwise" : "info"; color: facts.ink }
        Txt { Layout.fillWidth: true; text: facts.dataBlock.label || facts.dataBlock.text || ""; size: facts.textSize; strong: true; color: facts.ink }
        Txt { visible: facts.kind === "progress"; text: facts.kind==="progress" ? panel.formatNumber(facts.dataBlock.value,15) + "%" : ""; size: facts.textSize }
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
                Txt { Layout.fillWidth: true; text: ({pending:qsTranslate("ResponseFacts", "Expected"),running:qsTranslate("ResponseFacts", "Running"),success:qsTranslate("ResponseFacts", "Complete"),error:qsTranslate("ResponseFacts", "Error"),skipped:qsTranslate("ResponseFacts", "Skipped")})[modelData.state] + (modelData.detail ? " · " + modelData.detail : ""); size: facts.textSize-1; color: Theme.muted }
            }
        }
    }
}
