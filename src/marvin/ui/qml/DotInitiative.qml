import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

ColumnLayout {
    id: hub
    required property var controller
    readonly property var snapshot: controller.snapshot.initiative || ({})
    readonly property var p: snapshot.policy || ({})
    readonly property var sub: snapshot.subscription || ({})
    readonly property var labels: View.labels()
    readonly property var modes: View.modes()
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
        labels: [qsTranslate("DotInitiative", "Overview"), qsTranslate("DotInitiative", "Activity"), qsTranslate("DotInitiative", "Settings")]
        icons: ["magnifying-glass", "pulse", "gear-six"]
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
            readonly property bool queueKnown: !panel.dotReadFailed && decisions.pending != null
            readonly property int attentionCount: pending + (shell.initiativePendingOnly ? 0 : fresh)
            Card {
                Layout.fillWidth: true; pad: 16; spacing: 12
                GridLayout {
                    Layout.fillWidth: true; columns: hub.wide ? 2 : 1
                    uniformCellWidths: true; columnSpacing: 20; rowSpacing: 12
                    RowLayout {
                        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 11
                        Tile {
                            glyph: ({off:"chat-text",important:"flag",active:"pulse",companion:"planet"})[hub.p.level] || "pulse"
                            Layout.alignment: Qt.AlignTop; implicitWidth: 45; implicitHeight: 45
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 3
                            Txt { text: qsTranslate("DotInitiative", "Initiative mode"); size: 13; color: Theme.muted }
                            Txt { Layout.fillWidth: true; strong: true; size: 21; text: hub.mode?.[1] || qsTranslate("DotInitiative", "Unknown mode") }
                            Txt { Layout.fillWidth: true; visible: !!hub.mode; text: hub.mode?.[2] || ""; color: Theme.muted; size: 14 }
                            StatusLabel { visible: hub.p.paused_until > Date.now()/1000; glyph: "clock"; label: qsTranslate("DotInitiative", "Initiative paused"); ink: Theme.amber }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 6
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Txt { text: qsTranslate("DotInitiative", "Activity"); strong: true; size: 17 }
                            Badge { text: qsTranslate("DotInitiative", "24 hours") }
                        }
                        MetricStrip {
                            Layout.fillWidth: true; prominent: true
                            metrics: [
                                {label:qsTranslate("DotInitiative", "Messages"), icon:"chat-text", value:proposals.stats.messages},
                                {label:qsTranslate("DotInitiative", "Research"), icon:"magnifying-glass", value:proposals.stats.research},
                                {label:qsTranslate("DotInitiative", "Codex tasks"), icon:"codex-branch", value:proposals.stats.delegations}
                            ]
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                InitiativeConnection { Layout.fillWidth: true; Layout.maximumWidth: 650 }
            }
            Card {
                Layout.fillWidth: true; pad: 16; spacing: 9
                RowLayout {
                    Layout.fillWidth: true
                    SectionTitle {
                        Layout.fillWidth: true; glyph: "tray"
                        title: shell.initiativePendingOnly ? qsTranslate("DotInitiative", "Awaiting approval") : qsTranslate("DotInitiative", "Dot suggestions")
                        count: proposals.attentionCount || null
                    }
                    MarvinButton {
                        objectName: "proposalHistory"
                        visible: !shell.initiativePendingOnly
                        glyph: "clock-counter-clockwise"; text: hub.width > 410 ? qsTranslate("DotInitiative", "History") : ""
                        hint: qsTranslate("DotInitiative", "Suggestion history"); selected: proposals.showHistory; variant: "ghost"
                        onClicked: {
                            proposals.showHistory = !proposals.showHistory
                            panel.dotAction("read","",{})
                        }
                    }
                }
                EmptyState {
                    objectName: "emptyProposalQueue"
                    Layout.fillWidth: true; visible: proposals.queueKnown && !proposals.attentionCount && !proposals.showHistory
                    glyph: "tray"; title: qsTranslate("DotInitiative", "No new suggestions")
                    detail: shell.initiativePendingOnly ? qsTranslate("DotInitiative", "Operations needing approval will appear here.") :
                           qsTranslate("DotInitiative", "Dot findings and operations needing your decision will appear here.")
                }
                StatusLabel { visible: !proposals.queueKnown; glyph: "info"; label: qsTranslate("DotInitiative", "Queue data out of date") }
                ActionCenter { Layout.fillWidth: true; queue: proposals.decisions }
                MarvinButton { visible: !!proposals.decisions.next_cursor; text: qsTranslate("DotInitiative", "More pending operations"); onClicked: { shell.initiativePendingOnly = true; panel.dotAction("initiative_page",String(proposals.decisions.next_cursor),{}) } }
                MarvinButton { visible: shell.initiativePendingOnly; text: qsTranslate("DotInitiative", "All suggestions"); variant: "link"; onClicked: { shell.initiativePendingOnly = false; panel.dotAction("read","",{}) } }
                DotDiscoveries { visible: !shell.initiativePendingOnly; objectName: "discoveryQueue"; Layout.fillWidth: true; initiative: hub.snapshot; group: "new" }
                SectionTitle { visible: !shell.initiativePendingOnly && proposals.deferred > 0; glyph: "archive"; Layout.fillWidth: true; title: qsTranslate("DotInitiative", "Deferred"); count: proposals.deferred }
                DotDiscoveries { visible: !shell.initiativePendingOnly; Layout.fillWidth: true; initiative: hub.snapshot; group: "deferred" }
                SectionTitle { visible: proposals.showHistory; Layout.fillWidth: true; glyph: "clock-counter-clockwise"; title: qsTranslate("DotInitiative", "Suggestion history") }
                StatusLabel {
                    visible: proposals.showHistory && !pastOperations.rows.length && !pastFindings.rows.length
                    glyph: "archive"; label: qsTranslate("DotInitiative", "No reviewed suggestions yet")
                }
                ActionCenter { id: pastOperations; visible: proposals.showHistory; Layout.fillWidth: true; history: true; queue: proposals.queue }
                DotDiscoveries { id: pastFindings; visible: proposals.showHistory || !!hub.snapshot.selected_discovery; Layout.fillWidth: true; initiative: hub.snapshot; group: "history" }
                MarvinButton { visible: proposals.showHistory && !!proposals.queue.next_cursor; text: qsTranslate("DotInitiative", "Earlier operations"); onClicked: panel.dotAction("initiative_page",String(proposals.queue.next_cursor),{}) }
                MarvinButton { visible: !!hub.snapshot.discoveries?.next_cursor; text: qsTranslate("DotInitiative", "Earlier findings"); onClicked: panel.dotAction("discovery_page",String(hub.snapshot.discoveries.next_cursor),{}) }
            }
        }
    }
    Component { id: activity; InitiativeActivity { scope: hub } }
    Component { id: settings; InitiativeSettings { scope: hub } }
}
