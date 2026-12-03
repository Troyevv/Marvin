import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: daily
    objectName: "dailyBriefing"
    spacing: 18
    property date clock: new Date()
    readonly property var snapshot: panel.dot
    readonly property var report: snapshot.report || ({})
    readonly property var cards: report.cards || []
    readonly property var shown: snapshot.preferences?.categories || Object.keys(Categories.labels)
    readonly property var ordered: cards.map(c => c.category).concat(shown.filter(c => !cards.some(r => r.category === c)))
    readonly property bool stale: !!report.valid_until && Date.parse(report.valid_until) <= clock.getTime()
    readonly property var received: (snapshot.history || []).find(r => r.id === report.briefing_id)?.received
    Timer {
        running: daily.visible
        interval: 1000
        repeat: true
        onTriggered: daily.clock = new Date()
    }

    Heading {
        Layout.fillWidth: true
        title: "Ежедневный брифинг"
        MarvinButton {
            text: shell.waitingBriefing ? "Пропустить" : "К обзору"
            glyph: "caret-right"
            onClicked: {
                if (shell.waitingBriefing) {
                    shell.lateAfter = new Date().toISOString();
                    panel.dotAction("seen", daily.report.briefing_id || "", {});
                }
                shell.go("overview");
            }
        }
    }
    Card {
        Layout.fillWidth: true
        pad: daily.width < 600 ? 16 : 26
        GridLayout {
            Layout.fillWidth: true
            columns: daily.width < 620 ? 1 : 2
            rowSpacing: 12
            columnSpacing: 32
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: Qt.formatTime(daily.clock, "HH:mm:ss")
                    size: daily.width < 620 ? 44 : 58
                    strong: true
                }
                Txt {
                    text: daily.clock.toLocaleDateString(Qt.locale("ru_RU"), "dddd, d MMMM yyyy")
                    color: Theme.muted
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Badge {
                    text: shell.waitingBriefing ? "Ожидание публикации" : !daily.report.briefing_id ? "Сводки пока нет" : daily.stale ? "Устаревшая сводка" : shell.selectedBriefing ? "Из истории" : "Сохранённая сводка"
                    ink: daily.stale ? Theme.amber : Theme.blue
                }
                Txt {
                    Layout.fillWidth: true
                    text: daily.report.generated_at ? "Сформирован " + Categories.stamp(daily.report.generated_at) + " · зона отчёта " + daily.report.timezone : panel.dot.enabled ? "Сведения появятся после публикации через MCP." : "Модуль Dot выключен или недоступен."
                    color: Theme.muted
                }
                Txt {
                    visible: !!daily.received
                    text: "Получен " + Categories.stamp(daily.received)
                    color: Theme.muted
                    size: 13
                }
                ProgressBar {
                    visible: shell.waitingBriefing
                    indeterminate: panel.preferences.animations && visible
                    Layout.fillWidth: true
                    Accessible.name: "Ожидание свежей публикации"
                }
            }
        }
    }
    MarvinButton {
        visible: !!shell.selectedBriefing && !!daily.snapshot.history?.length && daily.snapshot.history[0].id !== shell.selectedBriefing
        text: "Открыть последнюю публикацию"
        onClicked: shell.openBriefing()
    }
    GridLayout {
        Layout.fillWidth: true
        columns: daily.width >= 720 ? 2 : 1
        uniformCellWidths: true
        rowSpacing: 14
        columnSpacing: 14
        Repeater {
            model: daily.ordered
            Card {
                required property string modelData
                readonly property var entry: daily.cards.find(c => c.category === modelData)
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 138
                RowLayout {
                    Layout.fillWidth: true
                    Glyph {
                        symbol: Categories.icons[modelData]
                        color: Theme.blue
                    }
                    Txt {
                        Layout.fillWidth: true
                        text: Categories.labels[modelData]
                        strong: true
                        size: 18
                    }
                    Badge {
                        visible: !!entry && entry.severity !== "info"
                        text: Categories.levels[entry?.severity] || ""
                        ink: entry?.severity === "critical" ? Theme.danger : Theme.amber
                    }
                }
                Txt {
                    visible: !!entry
                    Layout.fillWidth: true
                    size: 13
                    color: Theme.amber
                    text: !entry ? "" : entry.availability === "unavailable" ? "Источник недоступен" : !entry.observed_at ? "Свежесть неизвестна" : entry.availability === "last_known" || daily.stale || daily.clock.getTime() - Date.parse(entry.observed_at) > (entry.fresh_for_seconds || 3600) * 1000 ? "Данные устарели" : ""
                    Layout.maximumHeight: text ? implicitHeight : 0
                }
                Txt {
                    visible: !!entry
                    Layout.fillWidth: true
                    text: entry?.title || ""
                    strong: true
                }
                Txt {
                    Layout.fillWidth: true
                    text: entry?.text || "Нет сведений от источника"
                    color: entry ? Theme.text : Theme.muted
                }
                Txt {
                    visible: !!entry
                    Layout.fillWidth: true
                    size: 13
                    color: Theme.muted
                    text: entry ? "Заявленный источник · " + entry.provenance + "\nНаблюдение · " + Categories.stamp(entry.observed_at) : ""
                }
            }
        }
    }
    SettingRow {
        Layout.fillWidth: true
        title: "История брифингов"
        description: daily.snapshot.history?.length ? "Время получения на этом устройстве" : "Публикаций пока нет"
        MarvinButton {
            text: "Мониторинг"
            onClicked: shell.go("modules", "dot")
        }
    }
    Flow {
        Layout.fillWidth: true
        Layout.preferredHeight: childrenRect.height
        spacing: 8
        Repeater {
            model: daily.snapshot.history || []
            MarvinButton {
                required property var modelData
                text: Categories.stamp(modelData.received)
                selected: daily.report.briefing_id === modelData.id
                onClicked: {
                    shell.selectedBriefing = modelData.id;
                    panel.dotAction("read", modelData.id, {});
                }
            }
        }
    }
}
