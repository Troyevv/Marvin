import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: overview
    spacing: 20
    property alias dotBerth: companionSlot
    readonly property bool latePublication: !!shell.lateAfter && shell.unreadBriefing &&
        Date.parse(panel.dot.history[0].received) > Date.parse(shell.lateAfter)
    property int metric: 0
    readonly property bool compact: width < 900
    Item {
        id: titleBand
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.maximumWidth: Math.min(overview.width, shell.pageViewportWidth)
        implicitHeight: Math.max(titleTools.implicitHeight, companionDock.implicitHeight)
        RowLayout {
            id: titleTools
            anchors.left: parent.left
            anchors.right: companionDock.left
            anchors.rightMargin: 5
            anchors.verticalCenter: parent.verticalCenter
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 5
                Txt {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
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
                visible: overview.width >= 660
                objectName: "overviewPrimary"
                readonly property bool needsConnection: !panel.state.settings?.tunnel_id
                text: needsConnection ? "Подключить ChatGPT" : "Окно ответов"
                glyph: needsConnection ? "plug" : "monitor"
                variant: needsConnection ? "primary" : "normal"
                onClicked: shell.go("settings","",needsConnection ? 0 : 2)
            }
        }
        ColumnLayout {
            id: companionDock
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 0
            width: titleBand.width >= 660 ? 120 : 106
            Item {
                id: companionSlot
                objectName: "overviewDotBerth"
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: overview.width >= 660 ? 100 : 76
                Layout.preferredHeight: Layout.preferredWidth
            }
            Txt {
                Layout.alignment: Qt.AlignHCenter
                text: overview.latePublication ? "Поздний брифинг" : ({
                    unread: "Новый брифинг", disabled: "Dot выключен", error: "Недоступно",
                    pending: "Отправка", running: "В работе", sent: "Ожидаем ответ", answered: "Ответ получен"
                })[shell.dotActivity] || (shell.dotPassage.attentive ? "Открыть брифинг" : "Dot")
                color: shell.dotActivity === "unread" ? "#f3ce9d" : Theme.muted
                size: 13
                strong: shell.dotActivity === "unread"
            }
        }
    }
    MarvinButton {
        visible: overview.width < 660
        objectName: "overviewPrimary"
        text: !panel.state.settings?.tunnel_id ? "Подключить ChatGPT" : "Окно ответов"
        glyph: !panel.state.settings?.tunnel_id ? "plug" : "monitor"
        onClicked: shell.go("settings", "", panel.state.settings?.tunnel_id ? 2 : 0)
    }
    AssistantSurface { Layout.fillWidth: true }
    ActionCenter { Layout.fillWidth: true; compact: true; visible: queue.pending > 0; queue: panel.state.action_center || ({}) }
    GridLayout {
        Layout.fillWidth: true
        columns: overview.width < 975 ? 2 : 4
        rowSpacing: 14
        columnSpacing: 15
        uniformCellWidths: true
        Repeater {
            model: 4
            MetricCard {
                selected: overview.metric === index && value != null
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
                        glyph: modelData.module === "codex" ? "codex-branch" : modelData.kind === "message" ? "chat-text" : "shield-check"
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
