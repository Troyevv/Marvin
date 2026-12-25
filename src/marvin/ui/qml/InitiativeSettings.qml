pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

GridLayout {
    id: form
    required property var scope
    readonly property var policy: scope.p
    readonly property bool proactive: !!policy.level && policy.level !== "off"
    readonly property bool mayResearch: ["active","companion"].includes(policy.level)
    columns: proactive && width >= 1170 ? 2 : 1
    columnSpacing: 22; rowSpacing: 16

    component Toggle: SettingRow {
        id: toggle
        required property string setting
        Layout.fillWidth: true; titleSize: 18; descriptionSize: 15
        Switcher {
            objectName: "initiative-toggle-" + toggle.setting
            large: true; label: toggle.title
            checked: !!form.policy[toggle.setting]
            onClicked: form.scope.save(toggle.setting, !form.policy[toggle.setting])
        }
    }
    component CategorySet: ColumnLayout {
        id: categories
        required property string setting
        required property string title
        Layout.fillWidth: true
        spacing: 8
        Txt { text: categories.title; size: 16; color: Theme.muted; Layout.fillWidth: true }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
            Repeater {
                model: Object.keys(form.scope.labels)
                MarvinButton {
                    required property string modelData
                    text: form.scope.labels[modelData]
                    selected: (form.policy[categories.setting] || []).includes(modelData)
                    glyph: selected ? "check" : ""
                    variant: selected ? "primary" : "normal"
                    implicitHeight: 39; typeSize: 15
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
    InitiativeSources {
        visible: form.proactive
        Layout.fillWidth: true
        snapshot: form.scope.snapshot
        Layout.preferredWidth: Math.min(710, form.width * .42)
        Layout.alignment: Qt.AlignTop
    }
    ColumnLayout {
        id: existing
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
        Layout.preferredWidth: form.width * .58
        spacing: 16
        Card {
            Layout.fillWidth: true; pad: form.width >= 720 ? 22 : 14; spacing: 15
            SectionTitle { Layout.fillWidth: true; titleSize: 23; title: "Когда Dot может обратиться к вам"; glyph: "chat-text" }
            GridLayout {
                Layout.fillWidth: true; columns: width >= 1020 ? 4 : width >= 435 ? 2 : 1
                uniformCellWidths: true; rowSpacing: 10; columnSpacing: 12
                Repeater {
                    model: form.scope.modes
                    MarvinButton {
                        id: mode
                        required property var modelData
                        required property int index
                        Layout.fillWidth: true; Layout.fillHeight: true
                        implicitHeight: contentItem.implicitHeight + 28
                        padding: 14
                        objectName: "initiative-mode-" + modelData[0]
                        selected: form.policy.level === modelData[0]
                        Accessible.name: modelData[1] + ". " + modelData[2]
                        Accessible.checkable: true; Accessible.checked: selected
                        onClicked: form.scope.save("level",modelData[0])
                        background: Rectangle {
                            radius: 10
                            color: mode.selected ? Theme.selected : mode.hovered ? Theme.hover : Theme.bg
                            border.color: mode.selected || mode.visualFocus ? Theme.blue : Theme.border
                            border.width: mode.selected || mode.visualFocus ? 2 : 1
                        }
                        contentItem: ColumnLayout {
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true
                                Tile {
                                    objectName: "modeIcon-" + mode.modelData[0]
                                    glyph: ["chat-text","flag","magnifying-glass","planet"][mode.index]
                                    implicitWidth: 45; implicitHeight: 45
                                    ink: mode.selected ? Theme.blue : Theme.muted
                                }
                                Item { Layout.fillWidth: true }
                                Glyph {
                                    Layout.alignment: Qt.AlignTop
                                    symbol: mode.selected ? "check-circle" : "circle"
                                    color: mode.selected ? Theme.blue : Theme.border
                                    Layout.preferredWidth: 20; Layout.preferredHeight: 20
                                }
                            }
                            Txt { Layout.fillWidth: true; strong: true; size: 19; text: mode.modelData[1]; color: mode.selected ? Theme.blue : Theme.text }
                            Txt { Layout.fillWidth: true; Layout.fillHeight: true; verticalAlignment: Text.AlignTop; text: mode.modelData[2]; size: 15; color: Theme.muted }
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Flow {
                objectName: "initiativeSummary"
                Layout.fillWidth: true; Layout.preferredHeight: implicitHeight
                spacing: 12
                Txt { text: "Текущие настройки"; strong: true; size: 15 }
                StatusLabel { visible: !form.proactive; glyph: "chat-text"; label: form.policy.level === "off" ? "Только ответы на запросы" : "Настройки не получены" }
                StatusLabel { visible: form.proactive; glyph: "flag"; label: "Темы: " + (form.policy.categories?.length ?? "—") }
                StatusLabel { visible: form.proactive; glyph: "chat-text"; label: "Новых событий за 24 часа: до " + (form.policy.per_day ?? "—") }
                StatusLabel {
                    objectName: "initiativeResearchSummary"; visible: form.mayResearch
                    glyph: "magnifying-glass"; label: form.policy.discovery ? "Проектов для исследований: " + (form.policy.repositories?.length ?? "—") : "Исследования выключены"
                }
                StatusLabel {
                    visible: form.proactive; glyph: "codex-branch"
                    label: form.policy.delegate ? "Задач Codex в сутки: до " + (form.policy.tasks_per_day ?? "—") : "Codex выключен"
                }
            }
        }
        GridLayout {
            visible: form.proactive; Layout.fillWidth: true
            columns: existing.width >= 780 ? 2 : 1; uniformCellWidths: true; rowSpacing: 10; columnSpacing: 12
            Card {
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: form.width >= 720 ? 21 : 14; spacing: 13
                SectionTitle { Layout.fillWidth: true; titleSize: 21; title: "Темы и уведомления"; glyph: "flag" }
                CategorySet { title: "О чём Dot может вам писать"; setting: "categories" }
                Disclosure {
                    spacious: true
                    Layout.fillWidth: true; title: "Приоритетные темы"
                    CategorySet { title: "Какие события считать важными"; setting: "priority_categories" }
                }
                Toggle { title: "Разрешать важные уведомления"; setting: "important_in_quiet" }
                Disclosure {
                    spacious: true
                    Layout.fillWidth: true; title: "Частота и повторы"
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
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: form.width >= 720 ? 21 : 14; spacing: 13
                SectionTitle { Layout.fillWidth: true; titleSize: 21; title: "Возможности Dot"; glyph: "magnifying-glass" }
                Toggle {
                    visible: form.mayResearch
                    title: "Самостоятельные исследования"; setting: "discovery"
                    description: "Dot изучает выбранные проекты GitHub и ищет игры, если включены Steam и категория «Игры»."
                }
                ColumnLayout {
                    visible: form.mayResearch && !!form.policy.discovery
                    Layout.fillWidth: true; spacing: 5
                    ProjectPicker {
                        objectName: "initiativeProjects"
                        Layout.fillWidth: true
                        revision: form.scope.snapshot.github_project_revision || ""
                        allowed: form.policy.repositories || []
                        onAddProjects: projects => panel.dotAction("add_github_projects","",{revision:revision,repositories:projects})
                        onSaveProjects: projects => form.scope.save("repositories",projects)
                    }
                    Disclosure {
                        spacious: true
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
                        spacious: true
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
                                    implicitHeight: 39; typeSize: 15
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
                    spacious: true
            objectName: "initiativeAccess"
            Layout.fillWidth: true; title: "Разрешения и получатель"
            expanded: form.proactive && form.scope.sub.state === "permission_error"
            Repeater {
                model: ["dot_proactive","dot_read","dot_notify","dot_discovery","dot_delegate","codex_observations"]
                GrantRow { required property string modelData; Layout.fillWidth: true; grantName: modelData }
            }
            EventConnectionDetails { Layout.fillWidth: true; lease: form.scope.sub }
            Pair { visible: !!form.scope.sub.pending_url; Layout.fillWidth: true; label: "Получатель"; value: form.scope.sub.pending_url || "" }
            EventApprovalButton { visible: !!form.scope.sub.pending_url; text: "Разрешить этот адрес"; approvalAction: "approve_initiative"; lease: form.scope.sub }
            MarvinButton { visible: !!form.scope.sub.approved; text: "Отозвать подписку"; onClicked: panel.dotAction("forget_initiative","",{}) }
        }
    }
}
