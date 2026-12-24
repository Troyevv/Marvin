pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    required property var snapshot
    readonly property var policy: snapshot.policy || ({})
    property var changes: ({})
    property string stateText: ""
    property bool saving: false
    property string expanded: ""
    readonly property bool dirty: Object.keys(changes).length > 0
    readonly property var picked: changes.sources ?? policy.sources ?? []
    readonly property var groups: [
        ["resources","Ресурсы и процессы","stack"],
        ["storage","Хранилище и файлы","folder"],
        ["network","Сеть","initiative-network"],
        ["server","Сервер","stack"],
        ["steam","Steam","media-games"],
        ["edgpt","EDGPT","chat-text"],
        ["core","Ядро и обновления","download-simple"],
        ["desktop","Рабочий стол","desktop"],
        ["codex","Результаты Codex","cube"]
    ]
    readonly property var rights: ({
        dot_proactive:"инициатива Dot", dot_notify:"уведомления Dot",
        steam_wishlist_read:"цены и желаемое", steam_news_read:"новости Steam",
        system_inventory:"диагностика Windows", system_app_inventory:"процессы",
        system_event_metadata:"журнал Windows", system_file_metadata:"метаданные файлов",
        system_network:"сеть", edgpt_game:"игровые данные", edgpt_read:"статус источника", read:"состояние ядра",
        operations:"операции", desktop_metadata:"метаданные окон", codex_observations:"события Codex"
    })
    spacing: 11
    function edit(field, value) {
        const next = Object.assign({}, changes)
        if (JSON.stringify(value) === JSON.stringify(policy[field])) delete next[field]
        else next[field] = value
        changes = next
        stateText = ""
    }
    function blocked(key) {
        const missing = snapshot.blocked?.[key] || []
        if (key === "server" && picked.includes(key) && !missing.length) {
            if (!policy.categories?.includes("system")) return "Выберите тему «Система» для сообщений"
            if (!snapshot.server) return "Разрешите передачу сводки на этот ПК на сервере"
            if (snapshot.server.paused) return "Пауза на обслуживание"
            if (!snapshot.server.subscribed) return "Ожидаем подписку Dot на сервере"
        }
        if (!picked.includes(key) || !missing.length) return ""
        if (key === "network" && missing.includes("system_network")) return "Доступ к сети закрыт"
        if (key === "steam" && missing.length === 1) return "Закрыто · " + rights[missing[0]]
        return "Нет доступа · " + missing.map(g => rights[g]).join(", ")
    }
    function hour(key) { return String(changes[key] ?? policy[key] ?? 0).padStart(2,"0") + ":00" }
    Connections {
        target: panel
        function onDotLoaded(action) {
            if (action !== "initiative_settings" || !editor.saving) return
            editor.saving = false
            const saved = Object.keys(editor.changes).every(k =>
                JSON.stringify(editor.policy[k]) === JSON.stringify(editor.changes[k]))
            if (saved) editor.changes = ({})
            editor.stateText = saved ? "Настройки сохранены" : "Изменения не подтверждены"
        }
        function onInitiativeSaveFailed() {
            if (editor.saving) editor.stateText = "Не удалось сохранить. Повторите попытку."
            editor.saving = false
        }
    }
    component Line: Rectangle {
        Layout.fillWidth: true; implicitHeight: 1; color: Theme.border
    }
    component Icon: Glyph {
        Layout.preferredWidth: 23; Layout.preferredHeight: 23
        color: Theme.text
    }
    component Heading: Txt {
        Layout.fillWidth: true; size: 21; strong: true
    }
    Heading { text: "Источники" }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 0
        enabled: !editor.saving
        Repeater {
            model: editor.groups
            ColumnLayout {
                id: group
                required property int index
                required property var modelData
                readonly property string key: modelData[0]
                Layout.fillWidth: true; spacing: 0
                Line { visible: group.index > 0 }
                RowLayout {
                    Layout.fillWidth: true; spacing: 14
                    Layout.topMargin: 3; Layout.bottomMargin: 3
                    Icon { symbol: group.modelData[2] }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 1
                        Txt { Layout.fillWidth: true; text: group.modelData[1]; size: 17 }
                        Txt {
                            objectName: "initiative-blocked-" + group.key
                            Layout.fillWidth: true; visible: !!text; size: 14
                            color: editor.blocked(group.key) ? Theme.amber : Theme.muted
                            text: editor.blocked(group.key) || (group.key === "server" ? "Получать находки Dot после исследования служб и ресурсов" : group.key === "desktop" ? "Только контекст расследования" : "")
                        }
                    }
                    Switcher {
                        objectName: "initiative-source-" + group.key
                        label: group.modelData[1]; large: true
                        checked: editor.picked.includes(group.key)
                        onClicked: editor.edit("sources", editor.picked.includes(group.key)
                            ? editor.picked.filter(k => k !== group.key) : editor.picked.concat(group.key))
                    }
                }
                Loader {
                    Layout.fillWidth: true
                    Layout.bottomMargin: active ? 10 : 0
                    active: group.key === "steam" && editor.picked.includes("steam")
                    visible: active
                    sourceComponent: Component { DotSteamAccess { initiative: true } }
                }
            }
        }
    }
    Heading { text: "Бюджет инициативы"; Layout.topMargin: 5 }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 8
        enabled: !editor.saving
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "initiative-bell" }
            Txt { Layout.fillWidth: true; text: "Новых событий за 24 часа"; size: 16 }
            InitiativeNumber {
                objectName: "initiative-field-per_day"
                label: "Новых событий за 24 часа"; format: "number"; from: 1; to: 100
                Layout.preferredWidth: 106
                value: editor.changes.per_day ?? editor.policy.per_day ?? 8
                onValueModified: editor.edit("per_day", value)
            }
        }
        Line {}
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "clock" }
            Txt { Layout.fillWidth: true; text: "Интервал"; size: 16 }
            MarvinButton {
                objectName: "initiativeInterval"
                glyph: "caret-down"; text: duration.displayText
                Layout.preferredWidth: Math.min(174, editor.width * .48)
                selected: editor.expanded === "interval"
                onClicked: editor.expanded = selected ? "" : "interval"
            }
        }
        InitiativeNumber {
            id: duration
            visible: editor.expanded === "interval"
            objectName: "initiative-field-interval"
            Layout.alignment: Qt.AlignRight
            label: "Интервал"; format: "duration"; from: 1; to: 86400
            value: editor.changes.interval ?? editor.policy.interval ?? 300
            onValueModified: editor.edit("interval", value)
        }
        Line {}
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "initiative-moon" }
            Txt { Layout.fillWidth: true; text: "Тихие часы"; size: 16 }
            MarvinButton {
                objectName: "initiativeQuiet"
                glyph: "caret-down"
                text: editor.hour("quiet_start") + "–" + editor.hour("quiet_end")
                Layout.preferredWidth: Math.min(174, editor.width * .48)
                selected: editor.expanded === "quiet"
                onClicked: editor.expanded = selected ? "" : "quiet"
            }
        }
        Flow {
            visible: editor.expanded === "quiet"
            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 8
            Repeater {
                model: ["quiet_start","quiet_end"]
                InitiativeNumber {
                    required property string modelData
                    objectName: "initiative-field-" + modelData
                    label: modelData === "quiet_start" ? "С" : "До"
                    format: "clock"; from: 0; to: 23
                    value: editor.changes[modelData] ?? editor.policy[modelData] ?? 0
                    onValueModified: editor.edit(modelData, value)
                }
            }
        }
        Txt {
            visible: editor.expanded === "quiet"; Layout.fillWidth: true; size: 14
            text: "Время этого компьютера. Чтобы отключить тихие часы, укажите одинаковое время."
            color: Theme.muted
        }
    }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 12
        MarvinButton {
            objectName: "initiativeSave"
            implicitWidth: 216; implicitHeight: 43; typeSize: 17
            text: editor.saving ? "Сохранение…" : "Сохранить"
            glyph: "initiative-save"; enabled: editor.dirty && !editor.saving && !panel.dotReadFailed
            onClicked: {
                editor.saving = true
                panel.dotAction("initiative_settings", "", editor.changes)
            }
        }
        Txt {
            height: 43; visible: editor.snapshot.used != null; size: 15
            readonly property bool exhausted: editor.snapshot.used >= editor.policy.per_day
            color: exhausted ? Theme.amber : Theme.muted
            text: (exhausted ? "Бюджет исчерпан · " : "Использовано · ") + editor.snapshot.used + " из " + editor.policy.per_day
        }
    }
    Txt {
        Layout.fillWidth: true; visible: !!text; size: 15
        text: panel.dotReadFailed ? "Данные устарели. Дождитесь восстановления связи." : editor.stateText
        color: editor.dirty || panel.dotReadFailed ? Theme.amber : Theme.green
    }
}
