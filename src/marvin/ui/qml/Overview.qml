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
        readonly property bool narrow: width < 630
        implicitHeight: Math.max(companionDock.implicitHeight, counters.y + counters.height)
        Txt {
            id: heading
            anchors.left: parent.left
            anchors.right: setup.visible ? setup.left : companionDock.left
            y: titleBand.narrow ? (companionDock.implicitHeight - height) / 2 : 0
            text: "Обзор системы"
            size: titleBand.narrow ? 26 : 30
            strong: true
        }
        MarvinButton {
            id: setup
            objectName: "overviewPrimary"
            anchors.right: companionDock.left
            anchors.rightMargin: 6
            anchors.verticalCenter: heading.verticalCenter
            visible: !!panel.state.settings && !panel.state.settings.tunnel_id
            text: titleBand.narrow ? "" : "Подключить ChatGPT"
            hint: "Подключить ChatGPT"
            glyph: "plug"; variant: "link"
            onClicked: shell.go("settings", "", 0)
        }
        RowLayout {
            id: counters
            anchors.left: parent.left
            anchors.right: titleBand.narrow ? parent.right : companionDock.left
            anchors.rightMargin: titleBand.narrow ? 0 : 16
            y: (titleBand.narrow ? companionDock.implicitHeight : heading.height) + 6
            spacing: titleBand.narrow ? 5 : 9
            Repeater {
                model: ["modules", "tasks", "approvals"]
                OverviewCounter {
                    required property int index
                    required property string modelData
                    objectName: "overview-" + modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 160
                    Layout.minimumWidth: 0
                    tight: width < 200
                    title: ["Активные модули", "Задачи в работе", "Ожидают подтверждения"][index]
                    symbol: ["cube", "pulse", "shield-check"][index]
                    count: index === 0 ? (panel.state.modules ? shell.activeModules : -1) :
                           index === 1 ? (panel.state.counts?.active ?? -1) : (panel.state.action_center?.pending ?? panel.state.counts?.pending ?? -1)
                    statusText: count < 0 ? "Нет данных" : index === 0 ? "Из " + shell.modules.length :
                                index === 1 ? (count ? "В работе" : "Свободно") : (count ? "Нужно решение" : "Нет запросов")
                    accent: index === 2 ? Theme.amber : Theme.moduleStyle("system").ink
                    highlighted: index > 0 && count > 0
                    onClicked: {
                        if (index === 2) {
                            shell.dotTab = 4
                            shell.initiativeSection = 0
                            shell.initiativePendingOnly = true
                            shell.go("modules", "dot")
                        } else shell.go(modelData, "", 1)
                    }
                }
            }
        }
        ColumnLayout {
            id: companionDock
            anchors.right: parent.right
            anchors.top: parent.top
            spacing: 0
            width: titleBand.narrow ? 90 : 112
            Item {
                id: companionSlot
                objectName: "overviewDotBerth"
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: titleBand.narrow ? 56 : 88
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
