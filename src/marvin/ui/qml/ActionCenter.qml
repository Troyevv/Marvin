import QtQuick
import QtQuick.Layouts

Card {
    id: center
    pad: 14
    spacing: 8
    objectName: "actionCenter"
    property bool compact: false
    property var queue: ({})
    property bool expanded: false
    readonly property bool waiting: !compact && shell.initiativePendingOnly
    readonly property var rows: (queue.items || []).filter(row => !waiting || row.state === "awaiting_approval")
    readonly property var shown: expanded || waiting || compact ? rows : rows.slice(0,3)
    RowLayout {
        Layout.fillWidth: true
        Glyph { symbol: "shield-check"; color: Theme.blue; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
        Txt { Layout.fillWidth: true; text: center.waiting ? "Ожидают подтверждения" : "Предложенные операции"; size: 19; strong: true }
        Badge { text: "Ждут решения · " + (center.queue.pending || 0); ink: center.queue.pending ? Theme.amber : Theme.muted }
    }
    Txt { visible: !center.rows.length; text: center.compact || center.waiting ? "Ожидающих решений нет." : "Предложений пока нет."; color: Theme.muted }
    Repeater {
        model: center.shown
        ColumnLayout {
            id: item
            required property var modelData
            readonly property var op: modelData
            readonly property var plan: op.plan
            Layout.fillWidth: true
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt { Layout.fillWidth: true; strong: true; text: (item.plan.rollback_of ? "Восстановить значение" : "Изменить значение") + (item.plan.scope === "user" ? " в реестре пользователя" : " в системном реестре") }
            Txt { Layout.fillWidth: true; visible: !!item.op.reason; text: item.op.reason || "" }
            Txt {
                Layout.fillWidth: true; color: Theme.muted
                text: (item.op.event_id ? "Предложено Dot" : "Локальная операция") + "  ·  " +
                    (item.op.error === "permission_denied" && item.op.state === "cancelled" ? "Отклонено" : Theme.status(item.op.state))
                    + (item.op.observed ? "  ·  наблюдение " + Qt.formatDateTime(new Date(item.op.observed*1000),"dd.MM.yy HH:mm") : "")
            }
            Txt {
                visible: !center.compact; Layout.fillWidth: true
                text: item.plan.steps.map((s,i) => s.slot + "   " + (s.before ?? "отсутствует") + " → " + (s.after ?? "удаление") + "   ·   " + Theme.status(item.op.steps[i])).join("\n")
            }
            Txt {
                visible: !center.compact; Layout.fillWidth: true; color: Theme.muted
                text: (item.plan.elevation ? "Системный реестр · требуется UAC" : "Реестр текущего пользователя")
                      + " · откат через отдельный план · срок " + Qt.formatTime(new Date(item.plan.expires*1000),"HH:mm")
                      + (item.op.error ? " · " + Theme.error(item.op.error) : "")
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
        visible: !center.compact && (center.waiting || center.rows.length > 3)
        text: center.waiting ? "Все операции" : center.expanded ? "Свернуть историю" : "Показать все операции"
        onClicked: {
            if (center.waiting) {
                shell.initiativePendingOnly = false
                panel.dotAction("read", "", {})
            }
            center.expanded = !center.expanded
        }
    }
    MarvinButton {
        visible: center.compact && (center.queue.pending || 0) > 0
        text: "Открыть очередь Dot"; onClicked: { shell.dotTab = 4; shell.initiativeSection = 0; shell.initiativePendingOnly = true; shell.go("modules","dot"); }
    }
    MarvinButton {
        visible: (center.expanded || center.waiting) && !!center.queue.next_cursor
        text: "Более ранние операции"; onClicked: panel.dotAction("initiative_page",String(center.queue.next_cursor),{})
    }
}
