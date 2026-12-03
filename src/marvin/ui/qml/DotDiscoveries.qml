import QtQuick
import QtQuick.Layouts

Card {
    id: list
    pad: 14; spacing: 8
    objectName: "discoveryQueue"
    required property var initiative
    readonly property var page: initiative.discoveries || ({})
    property bool expanded: false
    property var selected: null
    property string confirmDelete: ""
    readonly property var stateLabels: ({new:"Новая",deferred:"Отложена",awaiting_consent:"Доступно задание для ручного запуска",
        analyzing:"Исследуется",fixing:"Готовится исправление",pr_created:"PR создан",not_confirmed:"Гипотеза не подтвердилась",failed:"Ошибка"})
    readonly property var checks: ({unknown:"нет подтверждённых данных",clear:"совпадений не найдено",match:"есть совпадение"})
    Component.onCompleted: if (initiative.selected_discovery) selected = initiative.selected_discovery
    onInitiativeChanged: if (initiative.selected_discovery) selected = initiative.selected_discovery
    RowLayout {
        Layout.fillWidth: true
        DotMark { Layout.preferredWidth: 36; Layout.preferredHeight: 36 }
        Txt { text: "Находки Dot"; strong: true; size: 20; Layout.fillWidth: true }
    }
    Txt { visible: !(list.page.items || []).length; text: "Сохранённых находок пока нет."; color: Theme.muted }
    Repeater {
        model: list.expanded ? (list.page.items || []) : (list.page.items || []).slice(0,3)
        ColumnLayout {
            id: row
            required property var modelData
            Layout.fillWidth: true
            Rectangle { implicitHeight: 1; Layout.fillWidth: true; color: Theme.border }
            Txt { text: row.modelData.repo + " · " + row.modelData.sha.slice(0,8); strong: true; Layout.fillWidth: true }
            Txt { text: row.modelData.hypothesis; Layout.fillWidth: true }
            Txt { text: list.stateLabels[row.modelData.state] || row.modelData.state; color: Theme.muted }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 5
                MarvinButton { text: "Подробнее"; onClicked: panel.dotAction("discovery_details",row.modelData.id,{}) }
                MarvinButton { text: "Отправить Codex"; visible: ["new","deferred","failed"].includes(row.modelData.state); onClicked: panel.discoveryDecision("send",row.modelData.id) }
                MarvinButton { text: "Не сейчас"; visible: row.modelData.state === "new"; onClicked: panel.discoveryDecision("defer",row.modelData.id) }
                MarvinButton {
                    text: list.confirmDelete === row.modelData.id ? "Подтвердить удаление" : "Удалить"
                    onClicked: {
                        if (list.confirmDelete === row.modelData.id) {
                            if (list.selected?.id === row.modelData.id) list.selected = null
                            panel.discoveryDecision("delete",row.modelData.id)
                            list.confirmDelete = ""
                        } else list.confirmDelete = row.modelData.id
                    }
                }
            }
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
    MarvinButton { visible: (list.page.items || []).length > 3; text: list.expanded ? "Свернуть список" : "Все находки"; onClicked: list.expanded = !list.expanded }
    MarvinButton { visible: list.expanded && !!list.page.next_cursor; text: "Более ранние находки"; onClicked: panel.dotAction("discovery_page",String(list.page.next_cursor),{}) }
}
