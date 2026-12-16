import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property var prefs: controller.p
    readonly property var sources: snapshot.sources || ({})
    readonly property var entries: snapshot.events || []
    readonly property string monitorState: panel.dotReadFailed ? "unavailable" : snapshot.local_monitor?.state || "waiting"
    readonly property bool observing: !!prefs.monitoring && ["observing", "partial"].includes(monitorState)
    readonly property bool sourceError: sources.system === "degraded" || ["unavailable", "degraded"].includes(sources.edgpt)
    readonly property var lastMemory: entries.find(event => event.kind === "memory" && event.freshness === "fresh")
    readonly property bool aboveThreshold: sources.system === "running" && !!lastMemory && lastMemory.value >= prefs.rule?.threshold
    spacing: 16
    DotActivity {
        Layout.fillWidth: true
        snapshot: page.snapshot
        controller: page.controller
    }
    DotHeader {
        Layout.fillWidth: true
        icon: "pulse"
        kicker: "Локальный мониторинг"
        title: panel.dotReadFailed ? "Нет связи со сборщиком" :
               page.prefs.monitoring === false ? "Наблюдение приостановлено" : page.observing ?
                   (page.aboveThreshold ? "Порог памяти превышен" : page.monitorState === "partial" ? "Часть источников недоступна" : page.sourceError ? "Источник требует внимания" : "Наблюдение активно") :
                   ({ stopped: "Сборщик остановлен", delayed: "Новое измерение задерживается", unavailable: "Ошибка измерения",
                      no_source: "Нет доступных источников" })[page.monitorState] || "Ожидание наблюдения"
        detail: page.snapshot.local_monitor?.last_sample_at ?
                    "Последнее локальное наблюдение · " + Categories.stamp(page.snapshot.local_monitor.last_sample_at * 1000) :
                    "Правило памяти и статус журнала игры проверяются на этом устройстве."
        ink: page.observing && page.aboveThreshold ? Theme.danger : page.sourceError && page.prefs.monitoring ? Theme.amber : Theme.blue
        Switcher {
            checked: !!page.prefs.monitoring
            label: "Локальный мониторинг"
            onClicked: page.controller.save("monitoring", !page.prefs.monitoring)
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        DotMemory {
            Layout.fillWidth: true
            Layout.preferredWidth: 760
            Layout.fillHeight: true
            events: page.entries
            threshold: page.prefs.rule?.threshold
            source: page.sources.system || ""
            observing: page.observing && page.sources.system === "running"
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 520
            Layout.fillHeight: true
            Txt {
                text: "Источники"
                strong: true
                size: 20
            }
            Repeater {
                model: ["system", "edgpt"]
                RowLayout {
                    required property string modelData
                    readonly property string stateCode: page.sources[modelData] || "unknown"
                    readonly property bool bad: ["unavailable", "degraded"].includes(stateCode)
                    Layout.fillWidth: true
                    spacing: 12
                    Glyph {
                        symbol: modelData === "system" ? "memory" : "planet"
                        color: bad ? Theme.amber : Theme.blue
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Txt {
                            text: Categories.labels[modelData]
                            strong: true
                        }
                        Txt {
                            Layout.fillWidth: true
                            size: 14
                            color: bad ? Theme.amber : Theme.muted
                            text: ({
                                    running: "Счётчик памяти доступен",
                                    available: "Журнал игры доступен",
                                    unavailable: "Журнал недоступен",
                                    unknown: "Ожидание наблюдения",
                                    degraded: "Ошибка источника",
                                    stopped: "Источник выключен"
                                })[stateCode] || "Нет сведений"
                        }
                    }
                    Glyph {
                        symbol: bad ? "warning" : ["available", "running"].includes(stateCode) ? "check-circle" : "clock"
                        color: bad ? Theme.amber : Theme.muted
                    }
                }
            }
            SettingRow {
                Layout.fillWidth: true
                title: "Steam"
                description: Categories.steamState(page.snapshot.steam, Date.now()) +
                    " · Сводка в каждом брифинге. Инициативные уведомления настраиваются отдельно."
                Switcher {
                    objectName: "dotMonitorSteam"
                    checked: !!page.prefs.steam_briefing
                    label: "Steam в брифинге"
                    onClicked: page.controller.save("steam_briefing", !page.prefs.steam_briefing)
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            SettingRow {
                Layout.fillWidth: true
                title: "Показ уведомления"
                description: page.snapshot.last_displayed ? Categories.stamp(page.snapshot.last_displayed) : "Подтверждений показа пока нет"
                MarvinButton {
                    text: "История"
                    variant: "link"
                    onClicked: shell.go("history")
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 760
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "clock-counter-clockwise"
                    color: Theme.blue
                }
                Txt {
                    text: "Журнал наблюдений"
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                text: "Новых событий пока нет."
                visible: !page.entries.length
                color: Theme.muted
            }
            Repeater {
                model: page.entries
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 7
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Glyph {
                            symbol: modelData.severity === "critical" ? "warning" : Categories.icons[modelData.category]
                            color: modelData.severity === "critical" ? Theme.danger : Theme.blue
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3
                            Txt {
                                text: modelData.summary
                                strong: true
                                Layout.fillWidth: true
                            }
                            Flow {
                                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
                                Badge { visible: modelData.severity === "critical"; text: "Критично"; ink: Theme.danger }
                                Badge { text: Categories.freshness[modelData.freshness] || "Время неизвестно"; ink: modelData.freshness === "stale" ? Theme.amber : Theme.muted }
                                Txt { height: 25; text: Categories.stamp(modelData.observed_at); color: Theme.muted; size: 13 }
                            }
                            Disclosure {
                                Layout.fillWidth: true; title: "Источник"
                                Pair { Layout.fillWidth: true; label: "Источник"; value: modelData.source }
                                Pair { Layout.fillWidth: true; label: "Идентификатор"; value: modelData.event_id }
                            }
                        }
                    }
                }
            }
            MarvinButton {
                text: "Создать тестовое событие"
                glyph: "flag"
                enabled: !!page.prefs.monitoring
                onClicked: panel.dotAction("test", "", {})
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 520
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "gauge"
                    color: Theme.blue
                }
                Txt {
                    text: "Правило памяти"
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                text: "Предупреждение появится, если нагрузка удержится выше порога."
                color: Theme.muted
                Layout.fillWidth: true
            }
            Repeater {
                model: [["threshold", "Порог загрузки, %", 1, 100], ["hysteresis", "Снижение для сброса, п. п.", 1, 50], ["duration", "Длительность превышения, с", 0, 3600], ["cooldown", "Пауза между сигналами, с", 30, 86400]]
                SettingRow {
                    required property var modelData
                    Layout.fillWidth: true
                    title: modelData[1]
                    DotNumber {
                        label: modelData[1]
                        from: modelData[2]
                        to: modelData[3]
                        value: page.prefs.rule?.[modelData[0]] ?? from
                        onValueModified: {
                            const rule = Object.assign({}, page.prefs.rule);
                            rule[modelData[0]] = value;
                            page.controller.save("rule", rule);
                        }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            Txt {
                text: "Тихие часы"
                strong: true
                size: 18
            }
            Txt {
                text: "Местное время. Одинаковые границы отключают интервал."
                color: Theme.muted
                Layout.fillWidth: true
            }
            RowLayout {
                Txt {
                    text: "С"
                }
                DotNumber {
                    label: "Начало тихих часов"
                    from: 0
                    to: 23
                    value: page.prefs.quiet_start ?? 22
                    onValueModified: page.controller.save("quiet_start", value)
                }
                Txt {
                    text: "до"
                }
                DotNumber {
                    label: "Окончание тихих часов"
                    from: 0
                    to: 23
                    value: page.prefs.quiet_end ?? 7
                    onValueModified: page.controller.save("quiet_end", value)
                }
            }
        }
    }
}
