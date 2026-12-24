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
            glyph: modelData.source === "server" ? "stack" : "magnifying-glass"; title: modelData.repo; summary: modelData.hypothesis
            source: "Исследование Dot"; timestamp: modelData.updated || modelData.created || 0
            stateCode: modelData.state
            status: View.findingStates[modelData.state] || "Нет данных"
            actions: [
                MarvinButton { objectName: "sendFinding-" + row.modelData.state; text: "Отправить Codex"; variant: "primary"; visible: row.modelData.source !== "server" && ["new","deferred","failed"].includes(row.modelData.state); onClicked: panel.discoveryDecision("send",row.modelData.id) },
                MarvinButton { text: "Не сейчас"; visible: row.modelData.state === "new"; onClicked: panel.discoveryDecision("defer",row.modelData.id) },
                MarvinButton { implicitHeight: 37; text: "Подробнее"; variant: "link"; onClicked: panel.dotAction("discovery_details",row.modelData.id,{}) },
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
        Layout.fillWidth: true
        visible: list.selected?.source === "server"
        Txt { Layout.fillWidth: true; text: list.selected?.finding?.title || ""; strong: true }
        Txt { Layout.fillWidth: true; text: list.selected?.finding?.received ? "Исследование Dot · " + Theme.observationTime(list.selected.finding.received * 1000) : ""; color: Theme.muted }
        RichBody {
            Layout.fillWidth: true
            Layout.preferredHeight: naturalHeight
            rich: list.selected?.finding?.response || ({})
            allowLinks: false
            interactive: false
        }
        MarvinButton { text: "Свернуть подробности"; onClicked: list.selected = null }
    }
    ColumnLayout {
        visible: !!list.selected && list.selected.source !== "server"
        Layout.fillWidth: true
        readonly property var f: list.selected?.finding || ({})
        id: detail
        Txt { Layout.fillWidth: true; text: detail.f.hypothesis || ""; strong: true }
        Pair { Layout.fillWidth: true; label: "Репозиторий"; value: detail.f.repository || "—" }
        Pair { Layout.fillWidth: true; label: "Ветка"; value: detail.f.branch || "—" }
        Pair { Layout.fillWidth: true; label: "Ревизия"; value: detail.f.sha || "—" }
        Pair {
            Layout.fillWidth: true; label: "Риск"
            value: ({low:"Низкий",medium:"Средний",high:"Высокий"})[detail.f.risk] || "Нет оценки"
            ink: detail.f.risk === "high" ? Theme.danger : detail.f.risk === "medium" ? Theme.amber : Theme.text
        }
        Pair { Layout.fillWidth: true; label: "Уверенность Dot"; value: detail.f.confidence == null ? "Нет оценки" : Math.round(100*detail.f.confidence) + "%" }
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
        SectionTitle { Layout.fillWidth: true; title: "Проверка совпадений" }
        Pair { Layout.fillWidth: true; label: "Issues"; value: list.checks[detail.f.open_issues] || "—" }
        Pair { Layout.fillWidth: true; label: "Pull requests"; value: list.checks[detail.f.open_prs] || "—" }
        Pair { Layout.fillWidth: true; label: "Задачи Codex"; value: list.checks[detail.f.active_tasks] || "—" }
        Txt { visible: !!list.selected?.handoff; Layout.fillWidth: true; text: "Текстовый Codex Marvin не имеет доступа к репозиторию и созданию PR. Задание для ручного запуска сохранено." }
        MarvinButton { visible: !!list.selected?.handoff; text: "Скопировать задание"; onClicked: panel.copy(list.selected.handoff) }
        MarvinButton { text: "Свернуть подробности"; onClicked: list.selected = null }
    }
}
