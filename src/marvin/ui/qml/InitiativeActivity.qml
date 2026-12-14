pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View
import "DotCategories.js" as Categories

ColumnLayout {
    id: feed
    required property var scope
    property int filter: 0
    property string picked: ""
    property string replying: ""
    readonly property var kinds: ["all","message","research","finding","codex","event"]
    readonly property var rows: View.rows(scope.snapshot,Theme).filter(r => !filter || r.kind === kinds[filter])
    readonly property var selection: rows.find(r => r.key === picked) || null
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
        Repeater {
            model: [qsTranslate("InitiativeActivity", "All activity"),qsTranslate("InitiativeActivity", "Messages"),qsTranslate("InitiativeActivity", "Research"),qsTranslate("InitiativeActivity", "Findings"),"Codex",qsTranslate("InitiativeActivity", "Events")]
            MarvinButton {
                required property int index
                required property string modelData
                selected: index === feed.filter
                variant: selected ? "primary" : "normal"
                text: modelData; typeSize: 14; implicitHeight: 32
                onClicked: feed.filter = index
            }
        }
    }
    Txt { visible: !feed.rows.length; text: qsTranslate("InitiativeActivity", "No entries yet."); color: Theme.muted }
    Repeater {
        model: feed.rows
        ColumnLayout {
            id: line
            required property var modelData
            Layout.fillWidth: true; spacing: 4
            ActivityRow { Layout.fillWidth: true; entry: line.modelData; onPicked: { feed.picked = feed.picked === entry.key ? "" : entry.key; feed.replying = "" } }
            Loader { Layout.fillWidth: true; active: line.modelData.key === feed.picked; sourceComponent: detail }
        }
    }
    Component {
        id: detail
        ColumnLayout {
            id: selected
            readonly property var dataRow: feed.selection || ({})
            readonly property var eventRow: (feed.scope.snapshot.history || []).find(e => e.id === (dataRow.event || dataRow.key))
            readonly property var messageRow: (feed.scope.snapshot.messages || []).find(m => m.id === eventRow?.message_id)
            spacing: 7
            Txt { text: [View.titles()[selected.dataRow.kind], selected.dataRow.at && Theme.observationTime(selected.dataRow.at*1000)].filter(Boolean).join(" · "); size: 14; color: Theme.muted }
            Txt { visible: !!text; text: selected.dataRow.detail || ""; Layout.fillWidth: true }
            Repeater {
                model: selected.eventRow ? [
                    [qsTranslate("InitiativeActivity", "First delivery attempt"), selected.eventRow.first_attempt_at],
                    [qsTranslate("InitiativeActivity", "Webhook confirmed delivery"), selected.eventRow.delivered_at],
                    [qsTranslate("InitiativeActivity", "Dot requested research"), selected.eventRow.investigated_at],
                    [qsTranslate("InitiativeActivity", "Message received"), selected.messageRow?.at], [qsTranslate("InitiativeActivity", "Briefing addendum received"), selected.eventRow.briefing_received]
                ] : []
                Pair {
                    required property var modelData
                    Layout.fillWidth: true; label: modelData[0]
                    readonly property var stamp: modelData[1]
                    value: stamp ? Categories.stamp(typeof stamp === "string" ? Date.parse(stamp) : stamp*1000) : qsTranslate("InitiativeActivity", "No timestamp")
                }
            }
            Pair {
                visible: !!selected.messageRow; Layout.fillWidth: true; label: qsTranslate("InitiativeActivity", "Message display")
                value: Theme.status(selected.messageRow?.delivery)
            }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
                MarvinButton { visible: !!selected.dataRow.discovery; text: qsTranslate("InitiativeActivity", "Open finding"); onClicked: panel.openDiscovery(selected.dataRow.discovery) }
                MarvinButton { visible: !!selected.dataRow.task; text: qsTranslate("InitiativeActivity", "Cancel task"); onClicked: panel.dotAction("cancel_delegation",selected.dataRow.task,{}) }
                MarvinButton { visible: !!selected.dataRow.message; text: qsTranslate("InitiativeActivity", "Open message"); onClicked: panel.messageDetails(selected.dataRow.message) }
                MarvinButton { visible: !!selected.dataRow.event && panel.dot.state !== "pr_testing"; text: qsTranslate("InitiativeActivity", "Reply"); onClicked: feed.replying = selected.dataRow.event }
            }
            Entry { id: reply; visible: !!feed.replying && feed.replying === selected.dataRow.event; Layout.fillWidth: true; maximumLength: 500; placeholderText: qsTranslate("InitiativeActivity", "Continue discussion") }
            MarvinButton { visible: reply.visible; enabled: !!reply.text.trim(); text: qsTranslate("InitiativeActivity", "Send"); onClicked: { panel.dotAction("follow_initiative", feed.replying, {question:reply.text}); reply.clear(); feed.replying = "" } }
        }
    }
}
