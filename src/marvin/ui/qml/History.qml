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
                          kind: shell.commandHistory ? "command" : ["", "message", "action", "audit"][category],
                          module: ["", "system", "edgpt", "desktop", "core", "codex", "dot"][group],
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
        target: shell
        function onCommandHistoryChanged() {
            if (shell.page === "history") {
                search.text = ""
                history.reset()
            }
        }
    }
    Connections {
        target: panel
        function onLanguageChanged() { history.refresh() }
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
        title: shell.commandHistory ? qsTranslate("History", "Command history") : qsTranslate("History", "History")
        subtitle: qsTranslate("History", "Responses, operations and local approval log.")
        MarvinButton {
            text: history.width > 700 ? qsTranslate("History", "Export") : ""
            hint: qsTranslate("History", "Export history")
            glyph: "download-simple"
            onClicked: exportDialog.open()
        }
    }
    FileDialog {
        id: exportDialog
        title: qsTranslate("History", "Export history")
        fileMode: FileDialog.SaveFile
        defaultSuffix: "json"
        nameFilters: ["JSON (*.json)"]
        onAccepted: panel.exportHistory(selectedFile.toString())
    }
    Card {
        Layout.fillWidth: true
        pad: 18
        spacing: 14
        MarvinButton {
            text: shell.commandHistory ? qsTranslate("History", "Back to all events") : qsTranslate("History", "Command history")
            glyph: "clock-counter-clockwise"
            onClicked: shell.commandHistory = !shell.commandHistory
        }
        GridLayout {
            Layout.fillWidth: true
            columns: history.width < 940 ? 1 : 2
            rowSpacing: 10
            Tabs {
                visible: !shell.commandHistory
                Layout.fillWidth: true
                Layout.preferredWidth: 400
                labels: [qsTranslate("History", "All"), qsTranslate("History", "Responses"), qsTranslate("History", "Actions"), qsTranslate("History", "Audit")]
                counts: [null, history.counts.message, history.counts.action, history.counts.audit]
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
                    placeholderText: qsTranslate("History", "Search history…")
                    maximumLength: 200
                    Layout.fillWidth: true
                    onTextEdited: debounce.restart()
                }
                Choice {
                    visible: !shell.commandHistory
                    model: [qsTranslate("History", "All modules"), qsTranslate("History", "System"), "EDGPT", "Desktop", "Marvin", "Codex", "Dot"]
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
            text: qsTranslate("History", "Recent events")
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
                        glyph: modelData.module === "codex" ? "codex-branch" : modelData.kind === "message" ? "chat-text" : modelData.kind === "action"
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
                                                       ? qsTranslate("History", "Audit") : qsTranslate("History", "Action")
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
                        hint: qsTranslate("History", "Entry details")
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
            title: qsTranslate("History", "No entries found")
            detail: qsTranslate("History", "Try another search or filter.")
            filters: true
            onResetRequested: {
                search.text = "";
                shell.commandHistory = false;
                history.category = 0;
                history.group = 0;
                history.reset();
            }
        }
        RowLayout {
            visible: history.next > 0 || history.previous.length > 0
            MarvinButton {
                text: qsTranslate("History", "Back")
                enabled: history.previous.length > 0
                onClicked: {
                    history.before = history.previous[history.previous.length - 1];
                    history.previous = history.previous.slice(0, -1);
                    history.refresh();
                }
            }
            MarvinButton {
                text: qsTranslate("History", "Next")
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
