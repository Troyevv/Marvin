import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

ColumnLayout {
    id: center
    objectName: "actionCenter"
    property var queue: ({})
    property bool history: false
    readonly property var rows: (queue.items || []).filter(r => (r.state !== "awaiting_approval") === history)
    spacing: 8
    Repeater {
        model: center.rows
        ProposalRow {
            id: item
            required property var modelData
            readonly property var op: modelData
            Layout.fillWidth: true
            glyph: "shield-check"
            accent: center.history ? Theme.muted : Theme.amber
            title: View.operationTitle(op); summary: op.reason || ""
            source: op.event_id ? "Dot · Система" : "Система"
            timestamp: op.observed || (op.proposed_at ? Date.parse(op.proposed_at)/1000 : 0)
            stateCode: op.state
            status: op.error === "permission_denied" && op.state === "cancelled" ? "Отклонено" : Theme.status(op.state)
            actions: [
                MarvinButton {
                    objectName: "reviewOperation"
                    implicitHeight: 37
                    text: item.op.state === "awaiting_approval" ? "Рассмотреть план" : "Подробнее"
                    variant: center.history ? "link" : "primary"
                    onClicked: item.op.state === "awaiting_approval" ? panel.reviewPlan(item.op.plan.operation_id) : panel.operationDetails(item.op.plan.operation_id)
                },
                MarvinButton {
                    visible: !!item.op.task_id && ["approved","running"].includes(item.op.state)
                    text: "Отменить выполнение"; onClicked: panel.cancelJob(item.op.task_id)
                }
            ]
        }
    }
}
