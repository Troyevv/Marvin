import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

ColumnLayout {
    id: list
    required property var initiative
    required property string group
    property var selected: null
    property string confirmDelete: ""
    readonly property var rows: (initiative.discoveries?.items || []).filter(f => group === "new" ? f.state === "new" : group === "deferred" ? f.state === "deferred" : !["new","deferred"].includes(f.state))
    readonly property var checks: ({unknown:qsTranslate("DotDiscoveries", "no verified data"),clear:qsTranslate("DotDiscoveries", "no matches"),match:qsTranslate("DotDiscoveries", "match found")})
    function syncSelection() {
        const requested = initiative.selected_discovery
        if (requested) {
            const state = requested.state || rows.find(r => r.id === requested.id)?.state
            selected = (state === "new" ? "new" : state === "deferred" ? "deferred" : "history") === group ? requested : null
        }
        else if (selected && rows.some(r => r.id === selected.id && r.state !== selected.state)) selected = null
    }
    Component.onCompleted: syncSelection()
    onInitiativeChanged: Qt.callLater(syncSelection)
    spacing: 6
    Repeater {
        model: list.rows
        ProposalRow {
            id: row
            required property var modelData
            Layout.fillWidth: true
            glyph: "magnifying-glass"; title: modelData.repo; summary: modelData.hypothesis
            source: qsTranslate("DotDiscoveries", "Dot research"); timestamp: modelData.updated || modelData.created || 0
            stateCode: modelData.state
            status: View.findingStates()[modelData.state] || qsTranslate("DotDiscoveries", "No data")
            actions: [
                MarvinButton { objectName: "sendFinding-" + row.modelData.state; text: qsTranslate("DotDiscoveries", "Send to Codex"); variant: "primary"; visible: ["new","deferred","failed"].includes(row.modelData.state); onClicked: panel.discoveryDecision("send",row.modelData.id) },
                MarvinButton { text: qsTranslate("DotDiscoveries", "Not now"); visible: row.modelData.state === "new"; onClicked: panel.discoveryDecision("defer",row.modelData.id) },
                MarvinButton { implicitHeight: 37; text: qsTranslate("DotDiscoveries", "Details"); variant: "link"; onClicked: panel.dotAction("discovery_details",row.modelData.id,{}) },
                MarvinButton {
                    visible: list.group !== "new" && !["analyzing","fixing"].includes(row.modelData.state)
                    text: list.confirmDelete === row.modelData.id ? qsTranslate("DotDiscoveries", "Confirm deletion") : qsTranslate("DotDiscoveries", "Delete")
                    onClicked: {
                        if (list.confirmDelete === row.modelData.id) {
                            panel.discoveryDecision("delete",row.modelData.id)
                            list.confirmDelete = ""
                        } else list.confirmDelete = row.modelData.id
                    }
                }
            ]
        }
    }
    ColumnLayout {
        visible: !!list.selected
        Layout.fillWidth: true
        readonly property var f: list.selected?.finding || ({})
        id: detail
        Txt { Layout.fillWidth: true; text: detail.f.hypothesis || ""; strong: true }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Repository"); value: detail.f.repository || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Branch"); value: detail.f.branch || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Revision"); value: detail.f.sha || "—" }
        Pair {
            Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Risk")
            value: ({low:qsTranslate("DotDiscoveries", "Low"),medium:qsTranslate("DotDiscoveries", "Medium"),high:qsTranslate("DotDiscoveries", "High")})[detail.f.risk] || qsTranslate("DotDiscoveries", "Not assessed")
            ink: detail.f.risk === "high" ? Theme.danger : detail.f.risk === "medium" ? Theme.amber : Theme.text
        }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Dot confidence"); value: detail.f.confidence == null ? qsTranslate("DotDiscoveries", "Not assessed") : Math.round(100*detail.f.confidence) + "%" }
        Repeater {
            model: detail.f.evidence || []
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                Txt { text: modelData.observation; Layout.fillWidth: true }
                MarvinButton { text: modelData.path + " · " + modelData.line; onClicked: Qt.openUrlExternally(modelData.link) }
            }
        }
        Txt { text: qsTranslate("DotDiscoveries", "Research plan"); strong: true }
        Repeater {
            model: detail.f.plan || []
            RowLayout {
                required property string modelData
                required property int index
                Layout.fillWidth: true
                Badge { text: String(index + 1); ink: Theme.blue }
                Txt { Layout.fillWidth: true; text: modelData }
            }
        }
        SectionTitle { Layout.fillWidth: true; title: qsTranslate("DotDiscoveries", "Match check") }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Issues"); value: list.checks[detail.f.open_issues] || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Pull requests"); value: list.checks[detail.f.open_prs] || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("DotDiscoveries", "Codex tasks"); value: list.checks[detail.f.active_tasks] || "—" }
        Txt { visible: !!list.selected?.handoff; Layout.fillWidth: true; text: qsTranslate("DotDiscoveries", "Marvin’s text-only Codex cannot access the repository or create PRs. The task was saved for manual use.") }
        MarvinButton { visible: !!list.selected?.handoff; text: qsTranslate("DotDiscoveries", "Copy task"); onClicked: panel.copy(list.selected.handoff) }
        MarvinButton { text: qsTranslate("DotDiscoveries", "Hide details"); onClicked: list.selected = null }
    }
}
