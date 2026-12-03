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
    readonly property var checks: ({unknown:"нет подтверждённых данных",clear:"совпадений не найдено",match:"есть совпадение"})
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
            source: "Исследование Dot"; timestamp: modelData.updated || modelData.created || 0
            status: View.findingStates[modelData.state] || "Нет данных"
            actions: [
                MarvinButton { text: "Отправить Codex"; variant: "primary"; visible: ["new","deferred","failed"].includes(row.modelData.state); onClicked: panel.discoveryDecision("send",row.modelData.id) },
                MarvinButton { text: "Не сейчас"; visible: row.modelData.state === "new"; onClicked: panel.discoveryDecision("defer",row.modelData.id) },
                MarvinButton { text: "Подробнее"; variant: "link"; onClicked: panel.dotAction("discovery_details",row.modelData.id,{}) },
                MarvinButton {
                    visible: list.group !== "new" && !["analyzing","fixing"].includes(row.modelData.state)
                    text: list.confirmDelete === row.modelData.id ? "Подтвердить удаление" : "Удалить"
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
        Txt { Layout.fillWidth: true; text: [detail.f.repository,detail.f.branch,detail.f.sha].filter(Boolean).join(" · "); color: Theme.muted }
        Txt { Layout.fillWidth: true; text: "Оценка Dot · риск " + (({low:"низкий",medium:"средний",high:"высокий"})[detail.f.risk] || "—") + " · уверенность " + Math.round(100*(detail.f.confidence || 0)) + "%" }
        Repeater {
            model: detail.f.evidence || []
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                Txt { text: modelData.observation; Layout.fillWidth: true }
                MarvinButton { text: modelData.path + " · " + modelData.line; onClicked: Qt.openUrlExternally(modelData.link) }
            }
        }
        Txt { text: "План исследования"; strong: true }
        Txt { text: (detail.f.plan || []).join("\n"); Layout.fillWidth: true }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: "По данным Dot · Issues: " + (list.checks[detail.f.open_issues] || "—") + " · PR: " + (list.checks[detail.f.open_prs] || "—")
                  + " · задачи Codex: " + (list.checks[detail.f.active_tasks] || "—")
        }
        Txt { visible: !!list.selected?.handoff; Layout.fillWidth: true; text: "Текстовый Codex Marvin не имеет доступа к репозиторию и созданию PR. Задание для ручного запуска сохранено." }
        MarvinButton { visible: !!list.selected?.handoff; text: "Скопировать задание"; onClicked: panel.copy(list.selected.handoff) }
        MarvinButton { text: "Свернуть подробности"; onClicked: list.selected = null }
    }
}
