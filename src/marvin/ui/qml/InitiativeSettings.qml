pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: form
    required property var scope
    readonly property var policy: scope.p
    readonly property bool proactive: !!policy.level && policy.level !== "off"
    readonly property bool mayResearch: ["active","companion"].includes(policy.level)
    spacing: 12

    component Toggle: SettingRow {
        id: toggle
        required property string setting
        Layout.fillWidth: true
        Switcher {
            objectName: "initiative-toggle-" + toggle.setting
            label: toggle.title
            checked: !!form.policy[toggle.setting]
            onClicked: form.scope.save(toggle.setting, !form.policy[toggle.setting])
        }
    }
    component CategorySet: ColumnLayout {
        id: categories
        required property string setting
        required property string title
        Layout.fillWidth: true
        spacing: 5
        Txt { text: categories.title; color: Theme.muted; Layout.fillWidth: true }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
            Repeater {
                model: Object.keys(form.scope.labels)
                MarvinButton {
                    required property string modelData
                    text: form.scope.labels[modelData]
                    selected: (form.policy[categories.setting] || []).includes(modelData)
                    glyph: selected ? "check" : ""
                    variant: selected ? "primary" : "normal"
                    implicitHeight: 30; typeSize: 14
                    Accessible.checkable: true; Accessible.checked: selected
                    onClicked: form.scope.flip(categories.setting, modelData)
                }
            }
        }
    }
    component Field: RowLayout {
        id: row
        required property string title
        required property string setting
        required property int minimum
        required property int maximum
        property string format: "number"
        Layout.fillWidth: true
        Txt { text: row.title; Layout.fillWidth: true; Layout.minimumWidth: 60 }
        InitiativeNumber {
            objectName: "initiative-field-" + row.setting
            label: row.title; format: row.format
            from: row.minimum; to: row.maximum
            value: form.policy[row.setting] ?? from
            onValueModified: form.scope.save(row.setting, value)
        }
    }
    Card {
        Layout.fillWidth: true; pad: 16; spacing: 10
        SectionTitle { Layout.fillWidth: true; title: "Когда Dot может обратиться к вам"; glyph: "chat-text" }
        GridLayout {
            Layout.fillWidth: true; columns: width >= 1000 ? 4 : width >= 430 ? 2 : 1
            uniformCellWidths: true; rowSpacing: 6; columnSpacing: 7
            Repeater {
                model: form.scope.modes
                MarvinButton {
                    id: mode
                    required property var modelData
                    Layout.fillWidth: true; Layout.fillHeight: true
                    implicitHeight: contentItem.implicitHeight + 20
                    padding: 10
                    objectName: "initiative-mode-" + modelData[0]
                    selected: form.policy.level === modelData[0]
                    Accessible.name: modelData[1] + ". " + modelData[2]
                    Accessible.checkable: true; Accessible.checked: selected
                    onClicked: form.scope.save("level",modelData[0])
                    background: Rectangle {
                        radius: 7
                        color: mode.selected ? Theme.selected : mode.hovered ? Theme.hover : Theme.bg
                        border.color: mode.selected || mode.visualFocus ? Theme.blue : Theme.border
                        border.width: mode.selected || mode.visualFocus ? 2 : 1
                    }
                    contentItem: ColumnLayout {
                        spacing: 3
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            Glyph {
                                symbol: mode.selected ? "check-circle" : "circle"
                                color: mode.selected ? Theme.blue : Theme.muted
                                Layout.preferredWidth: 17; Layout.preferredHeight: 17
                            }
                            Txt { Layout.fillWidth: true; strong: true; text: mode.modelData[1]; color: mode.selected ? Theme.blue : Theme.text }
                        }
                        Txt { Layout.fillWidth: true; text: mode.modelData[2]; size: 13; color: Theme.muted }
                    }
                }
            }
        }
    }
    GridLayout {
        visible: form.proactive; Layout.fillWidth: true
        columns: form.scope.wide ? 2 : 1; uniformCellWidths: true; rowSpacing: 10; columnSpacing: 12
        Card {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: 15; spacing: 10
            SectionTitle { Layout.fillWidth: true; title: "Темы и уведомления"; glyph: "flag" }
            CategorySet { title: "О чём Dot может вам писать"; setting: "categories" }
            Disclosure {
                Layout.fillWidth: true; title: "Приоритетные темы"
                CategorySet { title: "Какие события считать важными"; setting: "priority_categories" }
            }
            Disclosure {
                objectName: "initiativeQuiet"; Layout.fillWidth: true
                title: "Тихие часы   " + String(form.policy.quiet_start ?? 22).padStart(2,"0") + ":00 – "
                     + String(form.policy.quiet_end ?? 7).padStart(2,"0") + ":00"
                Field { title: "С"; setting: "quiet_start"; minimum: 0; maximum: 23; format: "clock" }
                Field { title: "До"; setting: "quiet_end"; minimum: 0; maximum: 23; format: "clock" }
                Toggle { title: "Разрешать важные уведомления"; setting: "important_in_quiet" }
            }
            Disclosure {
                Layout.fillWidth: true; title: "Частота и повторы"
                Field { title: "Сообщений за сутки"; setting: "per_day"; minimum: 1; maximum: 100 }
                Field { title: "Интервал между сообщениями"; setting: "interval"; minimum: 1; maximum: 86400; format: "duration" }
                Field { title: "Ожидание устойчивого события"; setting: "debounce"; minimum: 0; maximum: 300; format: "duration" }
                Field { title: "Интервал повторов"; setting: "cooldown"; minimum: 1; maximum: 86400; format: "duration" }
            }
            MarvinButton {
                text: form.policy.paused_until > Date.now()/1000 ? "Возобновить сообщения" : "Пауза на час"
                glyph: "clock"; variant: "ghost"
                onClicked: form.scope.save("paused_until", form.policy.paused_until > Date.now()/1000 ? 0 : Date.now()/1000 + 3600)
            }
        }
        Card {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: 15; spacing: 10
            SectionTitle { Layout.fillWidth: true; title: "Возможности Dot"; glyph: "magnifying-glass" }
            Toggle {
                visible: form.mayResearch
                title: "Самостоятельные исследования"; setting: "discovery"
                description: "Dot выбирает тему внутри разрешённых проектов."
            }
            ColumnLayout {
                visible: form.mayResearch && !!form.policy.discovery
                Layout.fillWidth: true; spacing: 5
                Txt { text: "Разрешённые проекты"; strong: true }
                Entry {
                    objectName: "initiativeProjects"
                    Layout.fillWidth: true; Accessible.name: "Разрешённые проекты через запятую"
                    placeholderText: "Владелец/репозиторий, через запятую"
                    text: (form.policy.repositories || []).join(", ")
                    onEditingFinished: form.scope.save("repositories", text.split(",").map(x => x.trim()).filter(Boolean))
                }
                Loader {
                    Layout.fillWidth: true
                    active: form.mayResearch && !!form.policy.discovery && !!form.scope.snapshot.github_project_revision
                    visible: active
                    sourceComponent: ProjectPicker {
                        revision: form.scope.snapshot.github_project_revision || ""
                        allowed: form.policy.repositories || []
                        onAddProjects: projects => panel.dotAction("add_github_projects","",{revision:revision,repositories:projects})
                    }
                }
                Disclosure {
                    Layout.fillWidth: true; title: "Частота исследований"
                    Field { title: "Исследований за сутки"; setting: "research_per_day"; minimum: 1; maximum: 24 }
                    Field { title: "Интервал"; setting: "research_interval"; minimum: 60; maximum: 86400; format: "duration" }
                }
            }
            Rectangle { visible: form.mayResearch; Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Toggle {
                title: "Привлекать Codex"; setting: "delegate"
                description: "Dot может попросить Codex разобрать сложное событие."
            }
            ColumnLayout {
                visible: !!form.policy.delegate; Layout.fillWidth: true; spacing: 8
                CategorySet { title: "Что можно передавать Codex"; setting: "delegate_categories" }
                Disclosure {
                    objectName: "initiativeCodexBudget"; Layout.fillWidth: true; title: "Бюджет и параметры Codex"
                    Field { title: "Задач за сутки"; setting: "tasks_per_day"; minimum: 1; maximum: 20 }
                    Field { title: "Резерв лимита, %"; setting: "reserve_percent"; minimum: 1; maximum: 99 }
                    Txt { Layout.fillWidth: true; text: "Максимальная глубина анализа"; color: Theme.muted }
                    Flow {
                        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 4
                        Repeater {
                            model: [["low","Низкая"],["medium","Средняя"],["high","Высокая"],["xhigh","Предельная"]]
                            MarvinButton {
                                required property var modelData
                                text: modelData[1]; selected: form.policy.max_effort === modelData[0]
                                glyph: selected ? "check" : ""; variant: selected ? "primary" : "normal"
                                implicitHeight: 30; typeSize: 14
                                Accessible.checkable: true; Accessible.checked: selected
                                onClicked: form.scope.save("max_effort",modelData[0])
                            }
                        }
                    }
                    Entry { Layout.fillWidth: true; Accessible.name: "Модель Codex"; placeholderText: "Модель из каталога Codex"; text: form.policy.model || ""; onEditingFinished: form.scope.save("model",text.trim() || null) }
                    Field { title: "Интервал задач"; setting: "task_interval"; minimum: 1; maximum: 86400; format: "duration" }
                    Field { title: "Срок выполнения задачи"; setting: "task_timeout"; minimum: 10; maximum: 900; format: "duration" }
                }
            }
        }
    }
    Disclosure {
        objectName: "initiativeAccess"
        Layout.fillWidth: true; title: "Разрешения и получатель"
        expanded: form.proactive && form.scope.sub.state === "permission_error"
        Repeater {
            model: ["dot_proactive","dot_read","dot_notify","dot_discovery","dot_delegate","codex_observations"]
            GrantRow { required property string modelData; Layout.fillWidth: true; grantName: modelData }
        }
        Pair { visible: !!form.scope.sub.pending_url; Layout.fillWidth: true; label: "Получатель"; value: form.scope.sub.pending_url || "" }
        MarvinButton { visible: !!form.scope.sub.pending_url; text: "Разрешить этот адрес"; onClicked: panel.dotAction("approve_initiative",form.scope.sub.pending_url,{}) }
        MarvinButton { visible: !!form.scope.sub.approved; text: "Отозвать подписку"; onClicked: panel.dotAction("forget_initiative","",{}) }
    }
}
