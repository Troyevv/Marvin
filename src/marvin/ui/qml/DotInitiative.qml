import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

ColumnLayout {
    id: hub
    required property var controller
    readonly property var snapshot: controller.snapshot.initiative || ({})
    readonly property var p: snapshot.policy || ({})
    readonly property var sub: snapshot.subscription || ({})
    readonly property var labels: View.labels
    readonly property var modes: View.modes
    readonly property var mode: modes.find(m => m[0] === p.level)
    readonly property bool wide: width >= 720
    spacing: 12
    function save(key, value) {
        let patch = {}
        patch[key] = value
        panel.dotAction("initiative_settings", "", patch)
    }
    function flip(key, value) {
        const current = p[key] || []
        save(key, current.includes(value) ? current.filter(x => x !== value) : current.concat(value))
    }
    Tabs {
        objectName: "initiativeTabs"
        Layout.fillWidth: true
        labels: ["Обзор", "Активность", "Настройки"]
        icons: ["squares-four", "clock-counter-clockwise", "gear-six"]
        compact: hub.width < 470
        tabHeight: 36
        selected: shell.initiativeSection
        onPick: index => shell.initiativeSection = index
    }
    Loader {
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [overview, activity, settings][shell.initiativeSection]
    }
    Component {
        id: overview
        ColumnLayout {
            id: proposals
            spacing: 10
            readonly property var queue: hub.snapshot.operations || ({})
            readonly property var stats: hub.snapshot.stats || ({})
            readonly property var decisions: hub.snapshot.pending_operations || queue
            readonly property int pending: decisions.pending || 0
            readonly property int fresh: stats.new_findings ?? (hub.snapshot.discoveries?.items || []).filter(f => f.state === "new").length
            readonly property int deferred: stats.deferred_findings ?? (hub.snapshot.discoveries?.items || []).filter(f => f.state === "deferred").length
            property bool showHistory: false
            GridLayout {
                Layout.fillWidth: true; columns: hub.wide ? 2 : 1; uniformCellWidths: true; columnSpacing: 18; rowSpacing: 10
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 3
                    Txt { Layout.fillWidth: true; strong: true; size: 19; text: hub.mode?.[1] || "Режим неизвестен" }
                    StatusLabel { visible: hub.p.paused_until > Date.now()/1000; label: "Инициатива на паузе"; glyph: "clock"; ink: Theme.amber }
                    InitiativeConnection { Layout.fillWidth: true }
                }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                    Txt { text: "За последние 24 часа"; strong: true }
                    MetricStrip {
                        Layout.fillWidth: true
                        metrics: [
                            {label:"Сообщения", icon:"chat-text", value:proposals.stats.messages},
                            {label:"Исследования", icon:"magnifying-glass", value:proposals.stats.research},
                            {label:"Задачи Codex", icon:"codex-branch", value:proposals.stats.delegations}
                        ]
                    }
                }
            }
            SectionTitle {
                Layout.fillWidth: true
                title: shell.initiativePendingOnly ? "Ожидают подтверждения" : "Требуют решения"
                count: proposals.pending + (shell.initiativePendingOnly ? 0 : proposals.fresh)
            }
            Txt { visible: proposals.pending + (shell.initiativePendingOnly ? 0 : proposals.fresh) === 0; text: "Новых предложений нет"; color: Theme.muted }
            ActionCenter { Layout.fillWidth: true; queue: proposals.decisions }
            MarvinButton { visible: !!proposals.decisions.next_cursor; text: "Ещё ожидающие операции"; onClicked: { shell.initiativePendingOnly = true; panel.dotAction("initiative_page",String(proposals.decisions.next_cursor),{}) } }
            MarvinButton { visible: shell.initiativePendingOnly; text: "Все предложения"; variant: "link"; onClicked: { shell.initiativePendingOnly = false; panel.dotAction("read","",{}) } }
            DotDiscoveries { visible: !shell.initiativePendingOnly; objectName: "discoveryQueue"; Layout.fillWidth: true; initiative: hub.snapshot; group: "new" }
            SectionTitle { visible: !shell.initiativePendingOnly; Layout.fillWidth: true; title: "Отложенные"; count: proposals.deferred }
            DotDiscoveries { visible: !shell.initiativePendingOnly; Layout.fillWidth: true; initiative: hub.snapshot; group: "deferred" }
            MarvinButton { visible: !shell.initiativePendingOnly; text: proposals.showHistory ? "Свернуть историю" : "История предложений"; glyph: proposals.showHistory ? "caret-down" : "caret-right"; variant: "link"; onClicked: { proposals.showHistory = !proposals.showHistory; shell.initiativePendingOnly = false; panel.dotAction("read","",{}) } }
            ActionCenter { visible: proposals.showHistory; Layout.fillWidth: true; history: true; queue: proposals.queue }
            DotDiscoveries { visible: proposals.showHistory || !!hub.snapshot.selected_discovery; Layout.fillWidth: true; initiative: hub.snapshot; group: "history" }
            MarvinButton { visible: proposals.showHistory && !!proposals.queue.next_cursor; text: "Более ранние операции"; onClicked: panel.dotAction("initiative_page",String(proposals.queue.next_cursor),{}) }
            MarvinButton { visible: !!hub.snapshot.discoveries?.next_cursor; text: "Более ранние находки"; onClicked: panel.dotAction("discovery_page",String(hub.snapshot.discoveries.next_cursor),{}) }
        }
    }
    Component { id: activity; InitiativeActivity { scope: hub } }
    Component { id: settings; InitiativeSettings { scope: hub } }
}
