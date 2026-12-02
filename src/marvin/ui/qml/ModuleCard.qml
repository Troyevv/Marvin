import QtQuick
import QtQuick.Layouts

Card {
    id: card
    spacing: catalog ? 22 : 12
    Layout.minimumHeight: catalog ? 410 : 160
    required property var module
    property bool catalog: false
    property bool on: module.state === "running"
    property color ink: module.name === "edgpt" ? "#e9b879" : module.name === "desktop" ? "#b6a5ed" : Theme.blue
    pad: catalog ? 22 : 18
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        Tile {
            glyph: module.icon
            ink: card.ink
            implicitWidth: catalog ? 46 : 37
            implicitHeight: implicitWidth
        }
        ColumnLayout {
            visible: !catalog
            spacing: 3
            Layout.fillWidth: true
            Txt {
                text: module.title
                strong: true
                size: 17
                TapHandler {
                    onTapped: shell.go("modules", module.name)
                }
            }
            Txt {
                text: module.short
                color: Theme.muted
                size: 13
            }
        }
        Item {
            visible: catalog
            Layout.fillWidth: true
        }
        Switcher {
            label: "Модуль " + module.title
            checked: card.on
            enabled: !panel.action
            onClicked: panel.module(module.name, !card.on)
        }
    }
    Txt {
        visible: catalog
        text: module.category
        size: 11
        color: Theme.muted
        font.letterSpacing: 1.3
    }
    Txt {
        visible: catalog
        text: module.title
        size: 24
        strong: true
    }
    Txt {
        visible: catalog
        text: module.description
        Layout.fillWidth: true
        Layout.minimumHeight: 42
        color: Theme.muted
    }
    RowLayout {
        visible: catalog
        Layout.fillWidth: true
        Repeater {
            model: module.name === "system" ? [["CPU", Theme.metric(panel.hardware.cpu) + " %"], ["RAM", Theme.gb(
                                                                                                      panel.hardware.ramUsed)
                                                                                                  + " ГБ"], ["Диски",
                                                                                                             panel.hardware.disks
                                                                                                             ? String(panel.hardware.disks.length) :
                                                                                                               "—"]] : module.name
                                              === "edgpt" ? [["Корабль", "—"], ["Система", "—"], ["Источник",
                                                                                                  module.source_available
                                                                                                  ? "Доступен" :
                                                                                                    "Нет данных"]] :
                                                            [["Режим", "Ввод отключён"], ["Инструменты", String(
                                                                                              module.tools?.length ?? 0)]]
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                Txt {
                    text: modelData[0]
                    size: 13
                    color: Theme.muted
                }
                Txt {
                    text: modelData[1]
                    size: 17
                    strong: true
                    Layout.fillWidth: true
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Badge {
            ink: module.error ? Theme.danger : card.on ? Theme.green : Theme.muted
            text: panel.transition[module.name] || (module.error ? "Ошибка" : card.on ? "● Включён" : "Отключён")
        }
        Txt {
            visible: !catalog
            text: module.error || (!card.on ? "История сохранена" : module.name === "edgpt" ? "Сборщик работает" :
                                                                                              module.name === "desktop"
                                                                                              ? "Ввод отключён" :
                                                                                                "Данные оборудования")
            color: Theme.muted
            size: 13
            Layout.fillWidth: true
        }
        Item {
            visible: catalog
            Layout.fillWidth: true
        }
        MarvinButton {
            visible: catalog
            text: "Открыть"
            glyph: "caret-right"
            variant: "ghost"
            onClicked: shell.go("modules", module.name)
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: !card.on ? "Сбор и инструменты остановлены." : module.name === "edgpt" ? (module.source_available
                                                                                            ? "Status.json доступен" :
                                                                                              "Источник Status.json недоступен") :
                                                                                           module.name === "system" ? (
                                                                                                                          panel.hardware.processes
                                                                                                                          != null ? (
                                                                                                                                        panel.hardware.disks
                                                                                                                                        || []).length
                                                                                                                                    + " накопителей · "
                                                                                                                                    + panel.hardware.processes
                                                                                                                                    + " процессов" :
                                                                                                                                    "Ожидание показателей") :
                                                                                                                      module.name
                                                                                                                      === "desktop"
                                                                                                                      ? "Снимок тестового окна по запросу" :
                                                                                                                        module.description
            color: Theme.muted
            size: 13
            Layout.fillWidth: true
        }
        MarvinButton {
            visible: !catalog
            glyph: "caret-right"
            variant: "link"
            hint: "Открыть модуль " + module.title
            onClicked: shell.go("modules", module.name)
        }
    }
}
