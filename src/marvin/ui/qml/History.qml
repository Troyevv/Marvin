import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs

ColumnLayout {
    id: history
    spacing: 20
    property int category: 0
    property int group: 0
    property int next: 0
    property int before: 0
    property var previous: []
    property var entries: []
    property var counts: ({})
    function refresh() {
        panel.history({
                          before: before,
                          kind: ["", "message", "action", "audit"][category],
                          module: ["", "system", "edgpt", "desktop", "core"][group],
                          query: search.text
                      });
    }
    function reset() {
        before = 0;
        previous = [];
        refresh();
    }
    Component.onCompleted: refresh()
    Connections {
        target: panel
        function onHistoryReady(data) {
            history.entries = data.items;
            history.next = data.next;
            history.counts = data.counts || {};
        }
        function onRecentChanged() {
            history.refresh();
        }
    }
    Heading {
        Layout.fillWidth: true
        title: "История"
        subtitle: "Ответы, операции и журнал локальных подтверждений."
        MarvinButton {
            text: history.width > 700 ? "Экспортировать" : ""
            hint: "Экспортировать историю"
            glyph: "download-simple"
            onClicked: exportDialog.open()
        }
    }
    FileDialog {
        id: exportDialog
        title: "Экспортировать историю"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "json"
        nameFilters: ["JSON (*.json)"]
        onAccepted: panel.exportHistory(selectedFile.toString())
    }
    Card {
        Layout.fillWidth: true
        Layout.minimumHeight: 65
        pad: 16
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Repeater {
                model: [["chat-text", "Ответы", "message", Theme.blue], ["check-circle", "Действия", "action",
                                                                         Theme.green], ["shield-check", "Аудит", "audit",
                                                                                        Theme.amber]]
                RowLayout {
                    required property var modelData
                    spacing: 6
                    Glyph {
                        symbol: modelData[0]
                        color: modelData[3]
                        implicitWidth: 18
                        implicitHeight: 18
                    }
                    Txt {
                        text: modelData[1]
                        size: 14
                        color: Theme.muted
                    }
                    Txt {
                        text: String(history.counts[modelData[2]] || 0)
                        strong: true
                    }
                }
            }
            Item {
                Layout.fillWidth: true
            }
            Txt {
                visible: history.width > 620
                text: "Сохраняется локально"
                color: Theme.muted
                size: 13
            }
        }
    }
    Card {
        Layout.fillWidth: true
        pad: 18
        spacing: 14
        GridLayout {
            Layout.fillWidth: true
            columns: history.width < 940 ? 1 : 2
            rowSpacing: 10
            Tabs {
                Layout.fillWidth: true
                Layout.preferredWidth: 400
                labels: ["Всё", "Ответы", "Действия", "Аудит"]
                selected: history.category
                onPick: index => {
                    history.category = index;
                    history.reset();
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 380
                Entry {
                    id: search
                    placeholderText: "Поиск по истории…"
                    maximumLength: 200
                    Layout.fillWidth: true
                    onTextEdited: debounce.restart()
                }
                Choice {
                    model: ["Все модули", "Система", "EDGPT", "Desktop", "Marvin"]
                    currentIndex: history.group
                    onActivated: index => {
                        history.group = index;
                        history.reset();
                    }
                }
            }
        }
        Timer {
            id: debounce
            interval: 220
            onTriggered: history.reset()
        }
        Txt {
            text: "Последние события"
            color: Theme.muted
            size: 13
        }
        Repeater {
            model: history.entries
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 9
                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Tile {
                        glyph: modelData.kind === "message" ? "chat-text" : modelData.kind === "action"
                                                              ? "check-circle" : "shield-check"
                        ink: modelData.kind === "action" ? Theme.green : Theme.blue
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Txt {
                            text: modelData.title
                            strong: true
                            size: 16
                            Layout.fillWidth: true
                        }
                        Txt {
                            text: modelData.summary
                            size: 14
                            color: Theme.muted
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            maximumLineCount: 1
                        }
                    }
                    ColumnLayout {
                        spacing: 3
                        Badge {
                            text: modelData.delivery ? Theme.status(modelData.delivery) : modelData.kind === "audit"
                                                       ? "Аудит" : "Действие"
                            ink: modelData.delivery ? Theme.green : Theme.muted
                        }
                        Txt {
                            text: Theme.stamp(modelData.at)
                            color: Theme.muted
                            size: 13
                        }
                    }
                    MarvinButton {
                        glyph: "caret-right"
                        hint: "Подробности записи"
                        variant: "ghost"
                        onClicked: shell.inspect(modelData)
                    }
                }
            }
        }
        EmptyState {
            visible: !history.entries.length
            Layout.fillWidth: true
            glyph: "magnifying-glass"
            title: "Записи не найдены"
            detail: "Попробуйте изменить запрос или выбрать другой фильтр."
            filters: true
            onResetRequested: {
                search.text = "";
                history.category = 0;
                history.group = 0;
                history.reset();
            }
        }
        RowLayout {
            visible: history.next > 0 || history.previous.length > 0
            MarvinButton {
                text: "Назад"
                enabled: history.previous.length > 0
                onClicked: {
                    history.before = history.previous[history.previous.length - 1];
                    history.previous = history.previous.slice(0, -1);
                    history.refresh();
                }
            }
            MarvinButton {
                text: "Далее"
                enabled: history.next > 0
                onClicked: {
                    history.previous = history.previous.concat([history.before]);
                    history.before = history.next;
                    history.refresh();
                }
            }
        }
    }
}
