import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: hub
    required property var controller
    readonly property var snapshot: controller.snapshot.initiative || ({})
    readonly property var p: snapshot.policy || ({})
    readonly property var sub: snapshot.subscription || ({})
    readonly property var labels: ({ development:"Разработка", games:"Игры", system:"Система", news:"Новости", everyday:"Общение", calendar:"Календарь", tasks:"Задачи" })
    readonly property var modes: [
        ["off", "Только ответы", "Отвечает, когда вы обращаетесь к Dot."],
        ["important", "Важные уведомления", "Сообщает о важных событиях в выбранных категориях."],
        ["active", "Активный помощник", "Замечает новые события и может исследовать разрешённые проекты."],
        ["companion", "Проактивный компаньон", "Также следит за развитием событий и предлагает продолжить обсуждение."]
    ]
    readonly property var mode: modes.find(m => m[0] === p.level)
    readonly property bool wide: width >= 720
    spacing: 12
    function save(key, value) {
        let patch = {}
        patch[key] = value
        panel.dotAction("initiative_settings", "", patch)
    }
    function flip(key, value) {
        const current = p[key] || []
        save(key, current.includes(value) ? current.filter(x => x !== value) : current.concat(value))
    }
    Tabs {
        objectName: "initiativeTabs"
        Layout.fillWidth: true
        labels: ["Обзор", "Активность", "Настройки"]
        icons: ["squares-four", "clock-counter-clockwise", "gear-six"]
        compact: hub.width < 470
        tabHeight: 36
        selected: shell.initiativeSection
        onPick: index => shell.initiativeSection = index
    }
    Loader {
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [overview, activity, settings][shell.initiativeSection]
    }
    Component {
        id: overview
        GridLayout {
            columns: hub.wide ? 2 : 1
            uniformCellWidths: true
            columnSpacing: 12
            rowSpacing: 12
            Card {
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                pad: 15; spacing: 5
                Txt { text: "Режим инициативы"; color: Theme.muted }
                Txt { text: hub.mode?.[1] || "Нет данных"; size: 22; strong: true; Layout.fillWidth: true }
                Txt { text: hub.mode?.[2] || ""; Layout.fillWidth: true }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.muted
                    text: !hub.controller.dotOn ? "Dot выключен" : hub.p.paused_until > Date.now()/1000 ? "Инициатива на паузе" :
                          hub.sub.subscribed ? "Dot включён · доставка подключена" : "Dot включён · доставка не подключена"
                }
                MarvinButton { visible: !!hub.sub.pending_url; text: "Проверить получателя"; onClicked: shell.initiativeSection = 2 }
            }
            Card {
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                pad: 15; spacing: 6
                Txt { text: "За последние 24 часа"; strong: true; size: 18 }
                Repeater {
                    model: [["messages","Инициативные сообщения"],["research","Самостоятельные исследования"],["delegations","Задачи Codex"]]
                    RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Txt { text: modelData[1]; Layout.fillWidth: true }
                        Txt { text: String(hub.snapshot.stats?.[modelData[0]] ?? "—"); size: 19; strong: true }
                    }
                }
            }
            ActionCenter { Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; queue: hub.snapshot.operations || ({}) }
            DotDiscoveries { Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; initiative: hub.snapshot }
        }
    }
    Component { id: activity; InitiativeActivity { scope: hub } }
    Component { id: settings; InitiativeSettings { scope: hub } }
}
