pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: feed
    required property var scope
    property int filter: 0
    property string picked: ""
    property string replying: ""
    readonly property var kinds: ["all","message","research","codex","event"]
    readonly property var titles: ({message:"Сообщение Dot", research:"Исследование", codex:"Задача Codex", event:"Событие"})
    readonly property var icons: ({message:"chat-text", research:"magnifying-glass", codex:"codex-branch", event:"pulse"})
    readonly property var researchStates: ({open:"В работе", no_finding:"Завершено без находки", saved:"Находка сохранена", duplicate:"Уже в очереди", known:"Совпадение найдено"})
    readonly property var eventNames: ({"codex.task_completed":"Завершение задачи Codex", "system.volume_space":"Свободное место на диске", "edgpt.session":"Игровая сессия"})
    readonly property var rows: {
        const s = scope.snapshot
        let out = []
        for (const m of s.messages || []) {
            const event = m.category.startsWith("initiative.") ? m.category.slice(11) : ""
            out.push({key:m.id, kind:"message", at:Date.parse(m.at)/1000, title:m.title || titles.message,
                      status:Theme.status(m.delivery), message:m.id, event:event})
        }
        for (const r of s.research || [])
            out.push({key:r.id, kind:"research", at:r.created, title:r.repo, detail:scope.labels[r.category],
                      status:r.state === "open" && r.expires <= Date.now()/1000 ? "Срок истёк" : researchStates[r.state], discovery:r.discovery_id})
        for (const d of s.delegations || [])
            out.push({key:d.id, kind:"codex", at:d.created, title:d.reason || titles.codex, status:Theme.status(d.state),
                      detail:[d.model, d.result, Theme.error(d.error)].filter(Boolean).join("\n"), task:d.finished ? "" : d.id})
        for (const e of s.history || []) {
            if (e.message_id && out.some(r => r.message === e.message_id)) continue
            out.push({key:e.id, kind:"event", at:e.observed, title:eventNames[e.kind] || scope.labels[e.category] || "Событие",
                      status:({waiting:"В ожидании",sending:"Отправка"})[e.state] || Theme.status(e.state),
                      message:e.message_id, event:e.message_id ? e.id : ""})
        }
        return out.filter(r => !filter || r.kind === kinds[filter]).sort((a,b) => b.at-a.at || a.key.localeCompare(b.key))
    }
    readonly property var selection: rows.find(r => r.key === picked) || rows[0] || null
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
        Repeater {
            model: ["Вся активность","Сообщения","Исследования","Codex","События"]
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
    Txt { visible: !feed.rows.length; text: "Пока нет записей."; color: Theme.muted }
    GridLayout {
        visible: !!feed.selection
        Layout.fillWidth: true
        columns: feed.scope.wide ? 2 : 1
        uniformCellWidths: true; columnSpacing: 12; rowSpacing: 10
        Card {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            pad: 12; spacing: 5
            Repeater {
                model: feed.rows
                ColumnLayout {
                    id: line
                    required property var modelData
                    Layout.fillWidth: true; spacing: 4
                    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                    RowLayout {
                        Layout.fillWidth: true
                        Glyph { symbol: feed.icons[line.modelData.kind]; color: Theme.blue; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Txt { text: line.modelData.title; strong: true; Layout.fillWidth: true }
                            Txt { text: feed.titles[line.modelData.kind] + " · " + Qt.formatDateTime(new Date(line.modelData.at*1000),"dd.MM.yy HH:mm"); color: Theme.muted; size: 14; Layout.fillWidth: true }
                        }
                        MarvinButton {
                            glyph: "caret-right"; hint: "Подробнее"; selected: feed.selection?.key === line.modelData.key
                            onClicked: { feed.picked = line.modelData.key; feed.replying = "" }
                        }
                    }
                    Loader {
                        Layout.fillWidth: true; active: !feed.scope.wide && feed.selection?.key === line.modelData.key
                        sourceComponent: detail
                    }
                }
            }
        }
        Loader { Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; visible: active; active: feed.scope.wide; sourceComponent: detail }
    }
    Component {
        id: detail
        Card {
            id: selected
            readonly property var dataRow: feed.selection || ({})
            pad: 12; spacing: 7
            Txt { text: feed.titles[selected.dataRow.kind] || ""; size: 14; color: Theme.muted }
            Txt { text: selected.dataRow.title || ""; size: 18; strong: true; Layout.fillWidth: true }
            Txt { text: selected.dataRow.status || ""; color: Theme.blue; Layout.fillWidth: true }
            Txt { visible: !!text; text: selected.dataRow.detail || ""; Layout.fillWidth: true }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
                MarvinButton { visible: !!selected.dataRow.discovery; text: "Открыть находку"; onClicked: panel.openDiscovery(selected.dataRow.discovery) }
                MarvinButton { visible: !!selected.dataRow.task; text: "Отменить задачу"; onClicked: panel.dotAction("cancel_delegation",selected.dataRow.task,{}) }
                MarvinButton { visible: !!selected.dataRow.message; text: "Открыть сообщение"; onClicked: panel.messageDetails(selected.dataRow.message) }
                MarvinButton { visible: !!selected.dataRow.event; text: "Ответить"; onClicked: feed.replying = selected.dataRow.event }
            }
            Entry { id: reply; visible: !!feed.replying && feed.replying === selected.dataRow.event; Layout.fillWidth: true; maximumLength: 500; placeholderText: "Продолжить обсуждение" }
            MarvinButton { visible: reply.visible; enabled: !!reply.text.trim(); text: "Отправить"; onClicked: { panel.dotAction("follow_initiative", feed.replying, {question:reply.text}); reply.clear(); feed.replying = "" } }
        }
    }
}
