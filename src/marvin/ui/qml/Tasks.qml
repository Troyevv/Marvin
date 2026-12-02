import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: tasks
    property int filter: 0
    spacing: 20
    property var filtered: []
    property int before: 0
    property int next: 0
    property var previous: []
    readonly property string category: ["all", "active", "done", "attention"][filter]
    function refresh() {
        panel.tasks(before, category);
    }
    Component.onCompleted: refresh()
    Connections {
        target: panel
        function onTaskPage(data) {
            if (data.before === tasks.before && data.category === tasks.category) {
                tasks.filtered = data.items;
                tasks.next = data.next;
            }
        }
        function onChanged() {
            tasks.refresh();
        }
    }
    Heading {
        Layout.fillWidth: true
        title: "Задачи и операции"
        subtitle: "Фоновые задачи, результаты и локальные подтверждения операций."
        MarvinButton {
            text: tasks.width > 700 ? "Проверить хранилища" : ""
            hint: "Проверить хранилища"
            glyph: "hard-drives"
            enabled: !panel.action && !!panel.state.pid
            onClicked: panel.startJob("verify_storage")
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: tasks.width < 555 ? 1 : 3
        uniformCellWidths: true
        columnSpacing: 14
        SummaryCard {
            Layout.fillWidth: true
            title: "В работе"
            value: String(shell.working)
            glyph: "stack"
        }
        SummaryCard {
            Layout.fillWidth: true
            title: "Ожидают решения"
            value: String(panel.state.counts?.pending || 0)
            glyph: "shield-check"
            ink: Theme.amber
        }
        SummaryCard {
            Layout.fillWidth: true
            title: "Завершено"
            value: String(panel.state.counts?.finished || 0)
            glyph: "check-circle"
            ink: Theme.green
        }
    }
    Txt {
        visible: shell.operations.length > 0
        text: "Системные операции"
        strong: true
        size: 18
    }
    Repeater {
        model: shell.operations
        Card {
            required property var modelData
            Layout.fillWidth: true
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Tile {
                    glyph: "shield-check"
                    ink: Theme.amber
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Txt {
                        text: modelData.title
                        strong: true
                        size: 16
                        Layout.fillWidth: true
                    }
                    Txt {
                        text: Theme.status(modelData.state) + " · Проверено шагов: " + modelData.verified + " / " + (
                                  modelData.total ?? "—")
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                }
                MarvinButton {
                    text: "Подробнее"
                    enabled: !!modelData.id
                    onClicked: panel.operationDetails(modelData.id)
                }
            }
        }
    }
    Tabs {
        Layout.fillWidth: true
        labels: ["Все задачи", "В работе", "Завершённые", "Требуют внимания"]
        selected: tasks.filter
        onPick: index => {
            tasks.filter = index;
            tasks.before = 0;
            tasks.previous = [];
            tasks.refresh();
        }
    }
    Card {
        Layout.fillWidth: true
        spacing: 14
        ColumnLayout {
            visible: !tasks.filtered.length
            Layout.fillWidth: true
            Layout.minimumHeight: 205
            Item {
                Layout.fillHeight: true
            }
            Glyph {
                symbol: "stack"
                Layout.alignment: Qt.AlignHCenter
                width: 30
                height: 30
            }
            Txt {
                text: tasks.filter === 1 ? "Нет активных задач" : "Нет задач"
                strong: true
                size: 17
                Layout.alignment: Qt.AlignHCenter
            }
            Txt {
                text: "По этому фильтру задач пока нет."
                color: Theme.muted
                Layout.alignment: Qt.AlignHCenter
            }
            Item {
                Layout.fillHeight: true
            }
        }
        Repeater {
            model: tasks.filtered
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Tile {
                        glyph: modelData.kind === "operation" ? "shield-check" : "hard-drives"
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Txt {
                            text: Theme.job(modelData.kind)
                            size: 16
                            strong: true
                        }
                        Txt {
                            text: "Проверено шагов: " + modelData.checkpoint + " / " + modelData.total
                            size: 13
                            color: Theme.muted
                        }
                        Txt {
                            text: "Обновлено " + Theme.stamp(modelData.updated)
                            size: 14
                            color: Theme.muted
                        }
                    }
                    Badge {
                        text: Theme.status(modelData.state)
                        ink: Theme.tone(modelData.state)
                    }
                    MarvinButton {
                        glyph: "caret-right"
                        hint: "Подробнее о задаче"
                        variant: "ghost"
                        onClicked: panel.jobDetails(modelData.id)
                    }
                }
                Bar {
                    Layout.fillWidth: true
                    visible: ["running", "queued"].includes(modelData.state)
                    value: modelData.total ? 100 * modelData.checkpoint / modelData.total : 0
                }
                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }
            }
        }
    }
    RowLayout {
        visible: tasks.next > 0 || tasks.previous.length > 0
        MarvinButton {
            text: "Назад"
            enabled: tasks.previous.length > 0
            onClicked: {
                tasks.before = tasks.previous[tasks.previous.length - 1];
                tasks.previous = tasks.previous.slice(0, -1);
                tasks.refresh();
            }
        }
        MarvinButton {
            text: "Далее"
            enabled: tasks.next > 0
            onClicked: {
                tasks.previous = tasks.previous.concat([tasks.before]);
                tasks.before = tasks.next;
                tasks.refresh();
            }
        }
    }
    Notice {
        Layout.fillWidth: true
        message: "Фоновые задачи продолжаются без открытого чата. Отмена останавливает следующие шаги. Выполненные изменения сохраняются."
    }
}
