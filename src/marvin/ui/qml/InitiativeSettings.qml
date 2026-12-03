pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

GridLayout {
    id: form
    required property var scope
    readonly property var policy: scope.p
    columns: scope.wide ? 2 : 1
    uniformCellWidths: true
    columnSpacing: 12
    rowSpacing: 12

    component Group: Card {
        id: group
        required property string title
        Layout.fillWidth: true
        pad: 14; spacing: 8
        Txt { text: group.title; strong: true; size: 18; Layout.fillWidth: true }
    }
    component Toggle: RowLayout {
        id: toggle
        required property string title
        required property string setting
        Layout.fillWidth: true
        Txt { text: toggle.title; Layout.fillWidth: true }
        Switcher {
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
            label: row.title; format: row.format
            from: row.minimum; to: row.maximum
            value: form.policy[row.setting] ?? from
            onValueModified: form.scope.save(row.setting, value)
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 12
        Group {
            title: "Уровень инициативности"
            Repeater {
                model: form.scope.modes
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 2
                    MarvinButton {
                        text: modelData[1]
                        glyph: selected ? "check-circle" : "circle"
                        selected: form.policy.level === modelData[0]
                        variant: selected ? "primary" : "ghost"
                        implicitHeight: 32
                        Accessible.checkable: true; Accessible.checked: selected
                        onClicked: form.scope.save("level", modelData[0])
                    }
                    Txt { text: modelData[2]; color: Theme.muted; size: 14; Layout.fillWidth: true; Layout.leftMargin: 12 }
                }
            }
        }
        Group {
            title: "Категории и разрешения"
            CategorySet { title: "Разрешённые категории"; setting: "categories" }
            CategorySet { title: "Важные категории"; setting: "priority_categories" }
            MarvinButton {
                id: accessButton
                property bool expanded: form.scope.sub.state === "permission_error"
                text: expanded ? "Скрыть разрешения" : "Настроить разрешения"
                glyph: "key"; onClicked: expanded = !expanded
            }
            Repeater {
                model: accessButton.expanded ? ["dot_proactive","dot_read","dot_notify","dot_discovery","dot_delegate","codex_observations"] : []
                GrantRow { required property string modelData; Layout.fillWidth: true; grantName: modelData }
            }
            Txt { visible: !!form.scope.sub.pending_url; text: form.scope.sub.pending_url || ""; Layout.fillWidth: true }
            MarvinButton { visible: !!form.scope.sub.pending_url; text: "Разрешить этот адрес"; onClicked: panel.dotAction("approve_initiative",form.scope.sub.pending_url,{}) }
            MarvinButton { visible: !!form.scope.sub.approved; text: "Отозвать подписку"; onClicked: panel.dotAction("forget_initiative","",{}) }
        }
        Group {
            title: "Уведомления"
            Field { title: "Интервал между сообщениями"; setting: "interval"; minimum: 1; maximum: 86400; format: "duration" }
            Field { title: "Сообщений за 24 часа"; setting: "per_day"; minimum: 1; maximum: 100 }
            Field { title: "Ожидание устойчивого события"; setting: "debounce"; minimum: 0; maximum: 300; format: "duration" }
            Field { title: "Интервал повторов"; setting: "cooldown"; minimum: 1; maximum: 86400; format: "duration" }
            MarvinButton {
                text: form.policy.paused_until > Date.now()/1000 ? "Возобновить" : "Пауза на 1 час"
                onClicked: form.scope.save("paused_until", form.policy.paused_until > Date.now()/1000 ? 0 : Date.now()/1000 + 3600)
            }
        }
        Group {
            title: "Тихие часы"
            Field { title: "Начало"; setting: "quiet_start"; minimum: 0; maximum: 23; format: "clock" }
            Field { title: "Окончание"; setting: "quiet_end"; minimum: 0; maximum: 23; format: "clock" }
            Toggle { title: "Разрешать важные уведомления"; setting: "important_in_quiet" }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 12
        Group {
            title: "Самостоятельные исследования"
            Toggle { title: "Разрешить Dot выбирать тему"; setting: "discovery" }
            Field { title: "Интервал исследований"; setting: "research_interval"; minimum: 60; maximum: 86400; format: "duration" }
        }
        Group {
            title: "Разрешённые проекты"
            Entry {
                Layout.fillWidth: true; Accessible.name: "Разрешённые проекты через запятую"
                placeholderText: "owner/repo, owner/project"
                text: (form.policy.repositories || []).join(", ")
                onEditingFinished: form.scope.save("repositories", text.split(",").map(x => x.trim()).filter(Boolean))
            }
        }
        Group {
            title: "Делегирование Codex"
            Toggle { title: "Разрешить анализ событий"; setting: "delegate" }
            CategorySet { title: "Категории для передачи"; setting: "delegate_categories" }
            Txt { text: "Максимальная глубина анализа"; color: Theme.muted; Layout.fillWidth: true }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
                Repeater {
                    model: [["low","Низкая"],["medium","Средняя"],["high","Высокая"],["xhigh","Предельная"]]
                    MarvinButton {
                        required property var modelData
                        text: modelData[1]; selected: form.policy.max_effort === modelData[0]
                        glyph: selected ? "check" : ""; variant: selected ? "primary" : "normal"
                        implicitHeight: 30; typeSize: 14
                        Accessible.checkable: true; Accessible.checked: selected
                        onClicked: form.scope.save("max_effort", modelData[0])
                    }
                }
            }
            Entry { Layout.fillWidth: true; Accessible.name: "Модель Codex"; placeholderText: "Модель из каталога Codex"; text: form.policy.model || ""; onEditingFinished: form.scope.save("model", text.trim() || null) }
            Field { title: "Интервал задач"; setting: "task_interval"; minimum: 1; maximum: 86400; format: "duration" }
            Field { title: "Срок выполнения задачи"; setting: "task_timeout"; minimum: 10; maximum: 900; format: "duration" }
        }
        Group {
            title: "Бюджет"
            Field { title: "Исследований за 24 часа"; setting: "research_per_day"; minimum: 1; maximum: 24 }
            Field { title: "Задач Codex за 24 часа"; setting: "tasks_per_day"; minimum: 1; maximum: 20 }
            Field { title: "Резерв лимита Codex, %"; setting: "reserve_percent"; minimum: 1; maximum: 99 }
        }
    }
}
