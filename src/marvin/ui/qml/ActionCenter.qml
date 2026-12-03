import QtQuick
import QtQuick.Layouts

Card {
    id: center
    objectName: "actionCenter"
    property bool compact: false
    property var queue: ({})
    property var rows: queue.items || []
    RowLayout {
        Layout.fillWidth: true
        Glyph { symbol: "shield-check"; color: Theme.blue; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
        Txt { Layout.fillWidth: true; text: "Предложенные операции"; size: 19; strong: true }
        Badge { text: "Ждут решения · " + (center.queue.pending || 0); ink: center.queue.pending ? Theme.blue : Theme.muted }
    }
    Txt { visible: !center.rows.length; text: center.compact ? "Ожидающих решений нет." : "Предложений пока нет."; color: Theme.muted }
    Repeater {
        model: center.rows
        ColumnLayout {
            id: item
            required property var modelData
            readonly property var op: modelData
            readonly property var plan: op.plan
            Layout.fillWidth: true
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt { Layout.fillWidth: true; strong: true; text: (item.plan.rollback_of ? "Откат" : "Изменение") + " тестовых маркеров · " + (item.plan.scope === "user" ? "HKCU" : "HKLM") }
            Txt { Layout.fillWidth: true; visible: !!item.op.reason; text: item.op.reason || "" }
            Txt {
                Layout.fillWidth: true; color: Theme.muted
                text: (item.op.event_id ? "Dot · " + item.op.source : "Core") + "  ·  " +
                    (item.op.error === "permission_denied" && item.op.state === "cancelled" ? "Отклонено" : Theme.status(item.op.state))
                    + (item.op.observed ? "  ·  наблюдение " + new Date(item.op.observed*1000).toLocaleString(Qt.locale("ru_RU")) : "")
            }
            Txt {
                visible: !center.compact; Layout.fillWidth: true
                text: item.plan.steps.map((s,i) => s.slot + "   " + (s.before ?? "отсутствует") + " → " + (s.after ?? "удаление") + "   ·   " + Theme.status(item.op.steps[i])).join("\n")
            }
            Txt {
                visible: !center.compact; Layout.fillWidth: true; color: Theme.muted
                text: (item.plan.elevation ? "Системный реестр · требуется UAC" : "Реестр текущего пользователя")
                      + " · откат через отдельный план · срок " + new Date(item.plan.expires*1000).toLocaleTimeString(Qt.locale("ru_RU"))
                      + (item.op.error ? " · " + item.op.error : "")
            }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 6
                MarvinButton {
                    text: item.op.state === "awaiting_approval" ? "Рассмотреть план" : "Подробности"
                    onClicked: item.op.state === "awaiting_approval" ? panel.reviewPlan(item.plan.operation_id) : panel.operationDetails(item.plan.operation_id)
                }
                MarvinButton {
                    visible: !!item.op.task_id && ["approved","running"].includes(item.op.state)
                    text: "Отменить выполнение"; onClicked: panel.cancelJob(item.op.task_id)
                }
            }
        }
    }
    MarvinButton {
        visible: center.compact && (center.queue.pending || 0) > 0
        text: "Открыть очередь Dot"; onClicked: { shell.dotTab = 4; shell.go("modules","dot"); }
    }
    MarvinButton {
        visible: !center.compact && !!center.queue.next_cursor
        text: "Более ранние операции"; onClicked: panel.dotAction("initiative_page",String(center.queue.next_cursor),{})
    }
}
