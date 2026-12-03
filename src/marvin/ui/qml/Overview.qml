import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "InitiativeView.js" as View

ColumnLayout {
    id: overview
    property alias dotBerth: companionSlot
    readonly property var initiative: panel.dot.initiative || ({})
    readonly property var stats: initiative.stats || ({})
    readonly property var latestProposal: {
        const f = initiative.discoveries?.items?.[0]
        const op = (panel.state.action_center?.items || [])[0]
        if (op && (!f || op.observed > f.created)) return {title: View.operationTitle(op), glyph: "shield-check"}
        return f ? {title: f.hypothesis, glyph: "magnifying-glass"} : null
    }
    readonly property var activity: {
        let rows = View.rows(initiative,Theme)
        for (const r of panel.latest) {
            if (r.kind === "message" && rows.some(i => i.message === r.object_id)) continue
            if (r.event?.startsWith("step.") || r.title === r.event) continue
            rows.push({kind:r.event?.startsWith("operation.") ? "operation" : "event",
                       state:r.delivery, at:Date.parse(r.at)/1000, title:r.title, status:r.delivery ? Theme.status(r.delivery) : r.summary, audit:r})
        }
        return rows.sort((a,b) => b.at-a.at).slice(0,5)
    }
    function openDot(section, pending) {
        shell.dotTab = 4
        shell.initiativeSection = section
        shell.initiativePendingOnly = pending
        shell.go("modules","dot")
    }
    MarvinButton {
        visible: panel.state.onboarding?.mode === "paused"
        text: "Продолжить настройку Marvin"
        onClicked: shell.go("onboarding")
    }
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.maximumWidth: overview.width * .64; text: "Обзор системы"; size: overview.width < 450 ? 24 : 30; strong: true }
        Badge { text: panel.state.pid && !panel.errorText ? "На связи" : "Нет связи"; ink: panel.state.pid && !panel.errorText ? Theme.green : Theme.muted }
        Item { Layout.fillWidth: true }
        MarvinButton {
            objectName: "overviewPrimary"; visible: !!panel.state.settings && !panel.state.settings.tunnel_id
            text: overview.width < 630 ? "" : "Подключить ChatGPT"; glyph: "plug"; hint: "Подключить ChatGPT"; variant: "link"
            onClicked: shell.go("settings","",0)
        }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: overview.width < 500 ? 4 : 9
        Repeater {
            model: ["modules","tasks","approvals"]
            OverviewCounter {
                required property int index
                required property string modelData
                objectName: "overview-" + modelData
                Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 160
                tight: width < 200
                title: ["Активные модули","Задачи в работе","Ожидают подтверждения"][index]
                symbol: ["cube","pulse","shield-check"][index]
                count: index === 0 ? (panel.state.modules ? shell.activeModules : -1) :
                       index === 1 ? panel.state.counts?.active ?? -1 : panel.state.action_center?.pending ?? -1
                statusText: count < 0 ? "Нет данных" : index === 0 ? "Из " + shell.modules.length :
                            index === 1 ? (count ? "В работе" : "Свободно") : (count ? "Нужно решение" : "Нет запросов")
                accent: index === 2 ? Theme.amber : Theme.blue
                highlighted: index > 0 && count > 0
                onClicked: index === 2 ? overview.openDot(0,true) : shell.go(modelData,"",1)
            }
        }
    }
    AssistantSurface { Layout.fillWidth: true }
    GridLayout {
        Layout.fillWidth: true; columns: overview.width >= 760 ? 2 : 1
        uniformCellWidths: true; columnSpacing: 12; rowSpacing: 10
        Card {
            objectName: "overviewDisks"
            Layout.fillWidth: true; Layout.fillHeight: true; pad: 14; spacing: 8
            RowLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "Состояние компьютера"; strong: true; size: 18 }
                MarvinButton { variant: "link"; glyph: "caret-right"; hint: "Открыть System"; onClicked: shell.go("modules","system") }
            }
            HardwareReadings { Layout.fillWidth: true; hardware: panel.hardware }
            StatusLabel {
                Layout.fillWidth: true; glyph: "clock"
                label: panel.hardware.measuredAt ? "Нагрузка измерена " + Theme.observationTime(panel.hardware.measuredAt*1000) : "Время измерения неизвестно"
            }
            Disclosure {
                visible: !!panel.state.system_snapshot?.completed_at; Layout.fillWidth: true
                title: "Сохранённая диагностика"
                Pair { Layout.fillWidth: true; label: "Проверка"; value: Theme.job("system_diagnostics",panel.state.system_snapshot?.category) }
                Pair { Layout.fillWidth: true; label: "Снимок получен"; value: Theme.observationTime(panel.state.system_snapshot?.completed_at) }
            }
            Repeater {
                model: (overview.initiative.history || []).filter(e => e.category === "system" && ["waiting","delivered"].includes(e.state) && e.priority > 0 && e.expires > shell.eventClock/1000).slice(0,2)
                StatusLabel { required property var modelData; Layout.fillWidth: true; glyph: "warning"; ink: Theme.amber; label: "Предупреждение System, " + Theme.observationTime(modelData.observed*1000) }
            }
        }
        Card {
            Layout.fillWidth: true; Layout.fillHeight: true; pad: 14; spacing: 6
            AbstractButton {
                id: dotHeading
                objectName: "overviewDotHeading"
                Layout.fillWidth: true
                Layout.leftMargin: -5; Layout.rightMargin: -5
                implicitHeight: 38
                horizontalPadding: 5; verticalPadding: 3
                text: "Активность Dot"
                Accessible.name: "Активность Dot. Перейти к предложениям и находкам"
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                onClicked: overview.openDot(0,false)
                Keys.onReturnPressed: click()
                Keys.onEnterPressed: click()
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                ToolTip.visible: hovered && !pressed
                ToolTip.delay: 550
                ToolTip.text: "Предложения и находки Dot"
                background: Rectangle {
                    radius: 7
                    color: dotHeading.down ? Theme.pressed : dotHeading.hovered ? Theme.hover : "transparent"
                    border.color: dotHeading.visualFocus ? Theme.blue : "transparent"
                    Behavior on color { ColorAnimation { duration: Theme.motion(dotHeading) } }
                }
                contentItem: RowLayout {
                    Txt { Layout.fillWidth: true; text: dotHeading.text; size: 18; strong: true }
                    Rectangle {
                        implicitWidth: 29; implicitHeight: 29; radius: width/2
                        color: dotHeading.hovered || dotHeading.visualFocus ? Theme.selected : Theme.raised
                        Glyph { anchors.centerIn: parent; width: 17; height: 17; symbol: "caret-right"; color: Theme.blue }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Item { id: companionSlot; objectName: "overviewDotBerth"; Layout.preferredWidth: 62; Layout.preferredHeight: 62 }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 2
                    Txt { Layout.fillWidth: true; strong: true; text: View.modes.find(m => m[0] === overview.initiative.policy?.level)?.[1] || "Режим неизвестен" }
                    StatusLabel { Layout.fillWidth: true; glyph: shell.dotActivity === "error" ? "warning" : "pulse"; ink: shell.dotActivity === "error" ? Theme.amber : Theme.muted
                        label: ({disabled:"Dot выключен",error:"Dot недоступен",pending:"Отправка запроса",running:"В работе",unread:"Новый брифинг",sent:"Ожидает ответа",answered:"Ответ получен",waiting:"Ожидает брифинг",idle:"Готов"})[shell.dotActivity] || "Нет данных" }
                }
            }
            InitiativeConnection { Layout.fillWidth: true }
            MetricStrip {
                Layout.fillWidth: true
                metrics: [
                    {label:"Исследования за сутки", icon:"magnifying-glass", value:overview.stats.research},
                    {label:"Новые находки", icon:"flag", value:overview.stats.new_findings},
                    {label:"Отложенные", icon:"archive", value:overview.stats.deferred_findings}
                ]
            }
            StatusLabel {
                visible: !!overview.latestProposal; Layout.fillWidth: true
                glyph: overview.latestProposal?.glyph || "flag"; label: overview.latestProposal?.title || ""
            }
        }
    }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 3
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: "Последняя активность"; strong: true; size: 18 }
            MarvinButton { text: "История"; variant: "link"; onClicked: shell.go("history") }
        }
        Repeater { model: overview.activity
            ActivityRow { required property var modelData; Layout.fillWidth: true; entry: modelData
                onPicked: { if (entry.audit) shell.inspect(entry.audit); else if (entry.discovery) panel.openDiscovery(entry.discovery); else if (entry.message) panel.messageDetails(entry.message); else overview.openDot(1,false) } }
        }
        Txt { visible: !overview.activity.length; text: "Событий пока нет"; color: Theme.muted }
    }
}
