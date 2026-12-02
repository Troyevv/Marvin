import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: overview
    spacing: 20
    property int metric: 0
    readonly property bool compact: width < 900
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 5
            Txt {
                text: "Обзор системы"
                size: 30
                strong: true
                font.letterSpacing: -.7
            }
            Flow {
                Layout.fillWidth: true
                Layout.preferredHeight: childrenRect.height
                spacing: 8
                Repeater {
                    model: [["Активные модули  " + shell.activeModules + "/" + shell.modules.length, "modules"],
                        ["Задачи в работе  " + shell.working, "tasks"], ["Ожидают подтверждения  " + (panel.state.counts
                                                                                                      ?.pending || 0),
                                                                         "tasks"]]
                    MarvinButton {
                        required property var modelData
                        text: modelData[0]
                        typeSize: 13
                        ink: Theme.muted
                        variant: "link"
                        onClicked: shell.go(modelData[1])
                    }
                }
            }
        }
        MarvinButton {
            text: overview.width > 670 ? "Показать окно ответов" : ""
            hint: "Показать окно ответов"
            glyph: "monitor"
            onClicked: panel.previewAnswer()
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: overview.width < 975 ? 2 : 4
        rowSpacing: 14
        columnSpacing: 15
        uniformCellWidths: true
        Repeater {
            model: 4
            MetricCard {
                selected: overview.metric === index
                Layout.fillWidth: true
                onPicked: overview.metric = index
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: overview.compact ? 1 : 2
        columnSpacing: 20
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 760
            Layout.fillHeight: true
            implicitHeight: 360
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    Txt {
                        text: "Производительность"
                        size: 17
                        strong: true
                    }
                    Txt {
                        text: (overview.metric > 1 ? "Использование памяти" : "Загрузка компонентов") + " за " + ({
                                                                                                                      60: "последнюю минуту",
                                                                                                                      300: "5 минут",
                                                                                                                      3600: "час"
                                                                                                                  })[shell.period]
                        size: 14
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                }
                Row {
                    spacing: 2
                    Repeater {
                        model: [["1 мин", 60], ["5 мин", 300], ["1 ч", 3600]]
                        MarvinButton {
                            required property var modelData
                            text: modelData[0]
                            selected: shell.period === modelData[1]
                            variant: "ghost"
                            typeSize: 12
                            implicitHeight: 29
                            onClicked: shell.period = modelData[1]
                        }
                    }
                }
            }
            RowLayout {
                spacing: 16
                Repeater {
                    model: overview.metric < 2 ? ["cpu", "gpu"] : ["cpu", "gpu", overview.metric === 2 ? "ram" : "vram"]
                    RowLayout {
                        required property string modelData
                        spacing: 5
                        Rectangle {
                            width: 6
                            height: 6
                            radius: 3
                            color: ({
                                        cpu: "#91aaff",
                                        gpu: "#b8a2e3",
                                        ram: "#85b5aa",
                                        vram: "#dab48b"
                                    })[modelData]
                        }
                        Txt {
                            text: modelData.toUpperCase() + "  " + Theme.metric(panel.hardware[modelData]) + (
                                      panel.hardware[modelData] != null ? "%" : "")
                            size: 13
                        }
                    }
                }
            }
            Chart {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 165
                period: shell.period
                keys: overview.metric < 2 ? ["cpu", "gpu"] : ["cpu", "gpu", overview.metric === 2 ? "ram" : "vram"]
            }
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: "Интервал 2 с"
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                MarvinButton {
                    text: "Подробнее о системе"
                    glyph: "caret-right"
                    variant: "link"
                    typeSize: 13
                    onClicked: shell.go("modules", "system")
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 392
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: "Подключение"
                    size: 17
                    strong: true
                    Layout.fillWidth: true
                }
                Glyph {
                    symbol: "plugs-connected"
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Tile {
                    glyph: shell.connected ? "plugs-connected" : shell.channel === "degraded" ? "warning" : "pulse"
                    ink: shell.connectionInk
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    Txt {
                        text: shell.channel === "connected" ? "ChatGPT подключён" : shell.channel === "recent_activity"
                                                              ? "Получен вызов через туннель" : "Канал OpenAI · "
                                                                + shell.connectionLabel
                        strong: true
                        size: 15
                        Layout.fillWidth: true
                    }
                    Txt {
                        text: shell.channel === "unknown" && panel.state.last_call ? "Последний вызов Gateway · " + Theme.stamp(panel.state.last_call) : "Secure MCP Tunnel"
                        size: 13
                        color: Theme.muted
                    }
                }
            }
            Repeater {
                model: [["Локальный runtime", panel.state.pid ? "Работает" : "Ожидание", panel.state.pid ? Theme.green :
                                                                                                           Theme.amber],
                    ["MCP на компьютере", panel.state.mcp === "listening" ? "Доступен" : "Ожидание", panel.state.mcp
                     === "listening" ? Theme.green : Theme.amber], ["Процесс туннеля", Theme.status(
                                                                        shell.tunnel.process), Theme.text],
                    ["Канал с OpenAI", shell.connectionLabel, shell.connectionInk], ["Маршрут", Theme.status(
                                                                                         panel.state.settings?.route
                                                                                         ?.mode), Theme.text],
                    ["Последний удалённый вызов", Theme.stamp(shell.tunnel.last_remote_call), Theme.text]]
                Pair {
                    required property var modelData
                    Layout.fillWidth: true
                    label: modelData[0]
                    value: modelData[1]
                    ink: modelData[2]
                }
            }
            Txt {
                text: "Изменения требуют подтверждения"
                size: 13
                color: Theme.muted
            }
            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Theme.border
            }
            MarvinButton {
                text: "Настроить подключение"
                glyph: "caret-right"
                variant: "link"
                typeSize: 13
                onClicked: shell.go("settings")
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: "Модули"
            size: 18
            strong: true
        }
        Badge {
            text: "Активно: " + shell.activeModules + "/" + shell.modules.length
        }
        Item {
            Layout.fillWidth: true
        }
        MarvinButton {
            text: "Все модули"
            glyph: "caret-right"
            variant: "link"
            onClicked: shell.go("modules")
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: shell.width <= 700 ? 1 : 3
        uniformCellWidths: true
        columnSpacing: 17
        rowSpacing: 12
        Repeater {
            model: shell.modules
            ModuleCard {
                required property var modelData
                module: modelData
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: shell.width <= 700 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 20
        rowSpacing: 16
        DiskCard {
            Layout.fillWidth: true
            Layout.fillHeight: true
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: "Последние события"
                    strong: true
                    size: 17
                    Layout.fillWidth: true
                }
                MarvinButton {
                    text: "История"
                    variant: "link"
                    onClicked: shell.go("history")
                }
            }
            Repeater {
                model: panel.latest
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 10
                    Tile {
                        glyph: modelData.kind === "message" ? "chat-text" : "shield-check"
                        implicitWidth: 33
                        implicitHeight: 33
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Txt {
                            text: modelData.title
                            size: 14
                            strong: true
                            Layout.fillWidth: true
                        }
                        Txt {
                            text: modelData.summary
                            size: 14
                            color: Theme.muted
                            Layout.fillWidth: true
                            maximumLineCount: 1
                            elide: Text.ElideRight
                        }
                    }
                    MarvinButton {
                        text: Theme.stamp(modelData.at)
                        typeSize: 12
                        variant: "ghost"
                        onClicked: shell.inspect(modelData)
                    }
                }
            }
            Txt {
                visible: panel.latest.length === 0
                text: "Событий пока нет"
                color: Theme.muted
            }
            Item { Layout.fillHeight: true }
        }
    }
}
