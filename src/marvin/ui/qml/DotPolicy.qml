import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    required property bool accessPage
    readonly property var prefs: controller.p
    readonly property string key: accessPage ? "allowed" : "categories"
    readonly property var chosen: prefs[key] || []
    readonly property var catalog: Object.keys(Categories.labels)
    readonly property var modes: ["daily", "always", "new"]
    readonly property var frequencies: ["Раз в день", "Каждое открытие", "Только новый брифинг"]
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        kicker: page.accessPage ? "Доступ к данным" : "При открытии центра"
        icon: page.accessPage ? "shield-check" : "book-open"
        title: page.accessPage ? (page.chosen.length ? "Выборочная передача" : "Выдача категорий закрыта") : !page.prefs.briefing ? "Брифинг выключен" : page.frequencies[page.modes.indexOf(page.prefs.frequency)] || "Частота не задана"
        detail: page.accessPage ? "Клиенты Gateway получают только разрешённые категории и только с действующим правом." : "После фирменного запуска центр откроет сводку по выбранному правилу."
        DotSignal {
            total: page.catalog.length
            count: page.chosen.length
            caption: page.accessPage ? "разрешено" : "выбрано"
            Layout.preferredWidth: 160
            Layout.preferredHeight: 110
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            Txt {
                text: page.accessPage ? "Разрешённые категории" : "Категории в сводке"
                strong: true
                size: 21
                Layout.fillWidth: true
            }
            Repeater {
                model: page.catalog
                ColumnLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Glyph {
                            symbol: Categories.icons[modelData]
                            color: page.chosen.includes(modelData) ? Theme.blue : Theme.muted
                        }
                        Txt {
                            text: Categories.labels[modelData]
                            strong: page.chosen.includes(modelData)
                            Layout.fillWidth: true
                        }
                        Switcher {
                            objectName: "dotCategory-" + modelData
                            label: Categories.labels[modelData]
                            checked: page.chosen.includes(modelData)
                            onClicked: page.controller.save(page.key, page.chosen.includes(modelData) ? page.chosen.filter(c => c !== modelData) : page.chosen.concat([modelData]))
                        }
                    }
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: page.accessPage ? "key" : "gear-six"
                    color: Theme.blue
                }
                Txt {
                    text: page.accessPage ? "Разрешения Gateway" : "Показ брифинга"
                    strong: true
                    size: 21
                    Layout.fillWidth: true
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: page.accessPage
                text: "Политика общая для клиентов MCP. Передачу каждого тестового изображения вы подтверждаете отдельно."
                color: Theme.muted
            }
            Repeater {
                model: page.accessPage ? ["dot_read", "dot_publish", "dot_notify", "dot_events", "dot_image"] : []
                GrantRow {
                    required property string modelData
                    grantName: modelData
                    Layout.fillWidth: true
                }
            }
            SettingRow {
                visible: !page.accessPage
                Layout.fillWidth: true
                title: "Брифинг при открытии"
                Switcher {
                    label: "Показ брифинга"
                    checked: !!page.prefs.briefing
                    onClicked: page.controller.save("briefing", !page.prefs.briefing)
                }
            }
            SettingRow {
                visible: !page.accessPage
                Layout.fillWidth: true
                title: "Частота"
                Choice {
                    model: page.frequencies
                    currentIndex: page.modes.indexOf(page.prefs.frequency)
                    onActivated: index => page.controller.save("frequency", page.modes[index])
                }
            }
            SettingRow {
                visible: !page.accessPage
                Layout.fillWidth: true
                title: "Ожидание публикации, с"
                DotNumber {
                    label: "Ожидание публикации в секундах"
                    from: 0
                    to: 15
                    value: page.prefs.wait_seconds ?? 3
                    onValueModified: page.controller.save("wait_seconds", value)
                }
            }
            MarvinButton {
                visible: !page.accessPage
                text: "Открыть брифинг"
                glyph: "book-open"
                onClicked: shell.openBriefing()
            }
        }
    }
}
