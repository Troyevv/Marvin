import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: tasks
    property int filter: shell.listFilter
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
        title: qsTranslate("Tasks", "Tasks and operations")
        subtitle: qsTranslate("Tasks", "Background tasks, results and local operation approvals.")
        MarvinButton {
            text: tasks.width > 700 ? qsTranslate("Tasks", "Verify storage") : ""
            hint: qsTranslate("Tasks", "Verify storage")
            glyph: "hard-drives"
            enabled: !panel.action && !!panel.state.pid
            onClicked: panel.startJob("verify_storage")
        }
    }
    Txt {
        visible: shell.operations.length > 0
        text: qsTranslate("Tasks", "System operations")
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
                    ink: Theme.tone(modelData.state)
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
                        visible: modelData.kind !== "codex"
                            text: qsTranslate("Tasks", "Steps verified: ") + modelData.verified + " / " + (modelData.total ?? "—")
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                }
                ColumnLayout {
                    visible: modelData.total > 0
                    Layout.preferredWidth: tasks.width > 700 ? 132 : 50
                    Bar { Layout.fillWidth:true; value:modelData.total ? 100 * modelData.verified/modelData.total : 0; ink:Theme.tone(modelData.state) }
                }
                MarvinButton {
                    text: Theme.status(modelData.state)
                    variant: "ghost"
                    glyph: "caret-right"
                    hint: qsTranslate("Tasks", "Open operation details")
                    ink: Theme.tone(modelData.state)
                    enabled: !!modelData.id
                    onClicked: panel.operationDetails(modelData.id)
                }
            }
        }
    }
    Tabs {
        Layout.fillWidth: true
        labels: [qsTranslate("Tasks", "All tasks"), qsTranslate("Tasks", "In progress"), qsTranslate("Tasks", "Completed"), qsTranslate("Tasks", "Needs attention")]
        Layout.topMargin: 8
        Layout.bottomMargin: 18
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
        EmptyState {
            visible: !tasks.filtered.length
            Layout.fillWidth: true
            glyph: "stack"
            title: tasks.filter === 1 ? qsTranslate("Tasks", "No active tasks") : qsTranslate("Tasks", "No tasks")
            detail: qsTranslate("Tasks", "Background tasks and approved operations will appear here.")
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
                        glyph: modelData.kind === "codex" ? "codex-branch" : modelData.kind === "operation" ? "shield-check" : "hard-drives"
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Txt {
                            text: Theme.job(modelData.kind)
                            size: 16
                            strong: true
                        }
                        Txt {
                            visible: modelData.kind !== "codex"
                            text: (modelData.kind === "edgpt_import" ? qsTranslate("Tasks", "Files read: ") : qsTranslate("Tasks", "Steps verified: ")) + modelData.checkpoint + " / " + modelData.total
                            size: 13
                            color: Theme.muted
                        }
                        Txt {
                            text: qsTranslate("Tasks", "Updated ") + Theme.stamp(modelData.updated)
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
                        hint: qsTranslate("Tasks", "Task details")
                        variant: "ghost"
                        onClicked: panel.jobDetails(modelData.id)
                    }
                }
                Bar {
                    Layout.fillWidth: true
                    visible: modelData.kind !== "codex" && ["running", "queued"].includes(modelData.state)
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
            text: qsTranslate("Tasks", "Back")
            enabled: tasks.previous.length > 0
            onClicked: {
                tasks.before = tasks.previous[tasks.previous.length - 1];
                tasks.previous = tasks.previous.slice(0, -1);
                tasks.refresh();
            }
        }
        MarvinButton {
            text: qsTranslate("Tasks", "Next")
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
        visible: tasks.filtered.length > 0
        message: qsTranslate("Tasks", "Background tasks continue with chat closed. Cancelling stops future steps. Completed changes remain.")
    }
}
