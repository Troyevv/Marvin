import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: op
    required property var operation
    readonly property var plan: operation.plan || ({})
    readonly property var steps: plan.steps || []
    readonly property bool review: operation.kind === "plan"
    readonly property bool undo: !!plan.rollback_of
    readonly property string hive: plan.elevation ? "HKLM" : "HKCU"
    readonly property int applied: (operation.steps || []).filter(s => s === "applied").length
    readonly property bool good: operation.state === "succeeded"
    readonly property color accent: review || operation.state === "partially_succeeded" ? Theme.amber : good
                                                                                          ? Theme.green : ["failed",
                                                                                                           "needs_review"].includes(
                                                                                                operation.state)
                                                                                            ? Theme.danger : Theme.blue
    readonly property string outcome: review ? (undo ? qsTranslate("OperationView", "Restore original values") : qsTranslate("OperationView", "Change test values")) :
                                               ({
                                                    succeeded: undo ? qsTranslate("OperationView", "Original values restored") :
                                                                      qsTranslate("OperationView", "Changes verified"),
                                                    partially_succeeded: qsTranslate("OperationView", "Some changes applied"),
                                                    failed: qsTranslate("OperationView", "Operation failed"),
                                                    cancelled: applied ? qsTranslate("OperationView", "Remaining steps cancelled") :
                                                                         qsTranslate("OperationView", "Operation cancelled"),
                                                    expired: qsTranslate("OperationView", "Plan expired"),
                                                    needs_review: qsTranslate("OperationView", "Result needs review"),
                                                    running: qsTranslate("OperationView", "Applying changes"),
                                                    approved: qsTranslate("OperationView", "Plan approved"),
                                                    awaiting_approval: qsTranslate("OperationView", "Awaiting decision")
                                                })[operation.state] || Theme.status(operation.state)
    function val(v) {
        return v == null ? qsTranslate("OperationView", "No value") : String(v);
    }
    spacing: 16
    Card {
        Layout.fillWidth: true
        color: Qt.rgba(op.accent.r, op.accent.g, op.accent.b, .07)
        border.color: Qt.rgba(op.accent.r, op.accent.g, op.accent.b, .25)
        pad: 16
        RowLayout {
            Layout.fillWidth: true
            spacing: 13
            Tile {
                implicitWidth: 48
                implicitHeight: 48
                glyph: op.review ? "shield-check" : op.good ? "check-circle" : op.operation.state === "running"
                                                              ? "arrows-clockwise" : "info"
                ink: op.accent
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 5
                Txt {
                    text: op.outcome
                    strong: true
                    size: 21
                    Layout.fillWidth: true
                }
                Txt {
                    text: op.review ? qsTranslate("OperationView", "Windows registry · ") + (op.plan.elevation ? qsTranslate("OperationView", "entire PC") :
                                                                                 qsTranslate("OperationView", "current user")) :
                                      qsTranslate("OperationView", "Steps verified: ") + op.applied + qsTranslate("OperationView", " of ") + op.steps.length
                    color: Theme.muted
                    size: 15
                    Layout.fillWidth: true
                }
            }
        }
        Bar {
            visible: !op.review
            Layout.fillWidth: true
            ink: op.accent
            value: op.applied * 100 / Math.max(1, op.steps.length)
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: op.width < 360 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 10
        rowSpacing: 8
        Fact {
            Layout.fillWidth: true
            Layout.fillHeight: true
            label: qsTranslate("OperationView", "Risk")
            value: op.plan.elevation ? qsTranslate("OperationView", "Machine settings") : qsTranslate("OperationView", "User settings")
            glyph: "shield-check"
            ink: Theme.amber
        }
        Fact {
            Layout.fillWidth: true
            Layout.fillHeight: true
            label: qsTranslate("OperationView", "Elevation")
            value: op.review ? (op.plan.elevation ? qsTranslate("OperationView", "UAC consent required") : qsTranslate("OperationView", "Not required"))
                    : (op.plan.elevation ? qsTranslate("OperationView", "Plan required elevation") : qsTranslate("OperationView", "No elevation required"))
            glyph: "lock-simple"
            ink: op.plan.elevation ? Theme.amber : Theme.green
        }
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        Glyph {
            symbol: "arrows-clockwise"
            color: Theme.blue
        }
        Txt {
            text: op.undo && op.good ? qsTranslate("OperationView", "Saved values restored and verified.") : !op.review && !op.applied
                                       && ["cancelled", "failed", "expired"].includes(op.operation.state)
                                       ? qsTranslate("OperationView", "No confirmed changes to roll back.") : op.undo
                                         ? qsTranslate("OperationView", "Rollback restores the saved values only if the current values match the plan.") :
                                           qsTranslate("OperationView", "Rollback requires a separate plan and is available until the values change again.")
            Layout.fillWidth: true
            color: Theme.muted
            size: 15
        }
    }
    SectionTitle {
        Layout.fillWidth: true
        title: op.review ? qsTranslate("OperationView", "Proposed changes") : qsTranslate("OperationView", "Operation steps")
        glyph: "list-checks"
    }
    Repeater {
        model: op.steps
        Card {
            required property var modelData
            required property int index
            Layout.fillWidth: true
            color: Theme.surface
            pad: 13
            spacing: 9
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: "MarvinR13Probe" + modelData.slot
                    strong: true
                    size: 16
                    Layout.fillWidth: true
                }
                Badge {
                    text: op.review ? "DWORD" : Theme.status(op.operation.steps?.[index])
                    ink: op.review ? Theme.muted : op.operation.steps?.[index] === "applied" ? Theme.green : Theme.amber
                }
            }
            Txt {
                text: op.hive + "\\Software"
                color: Theme.muted
                size: 14
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Fact {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    label: qsTranslate("OperationView", "Before")
                    value: op.val(modelData.before)
                    ink: Theme.muted
                    glyph: "clock-counter-clockwise"
                }
                Glyph {
                    symbol: "caret-right"
                    color: Theme.muted
                }
                Fact {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    label: !op.review && op.operation.steps?.[index] !== "applied" ? qsTranslate("OperationView", "Planned") : op.undo && op.review
                                                                                     ? qsTranslate("OperationView", "Restore") : qsTranslate("OperationView", "After")
                    value: op.val(modelData.after)
                    ink: op.good ? Theme.green : Theme.blue
                    glyph: op.undo ? "arrows-clockwise" : "check-circle"
                }
            }
        }
    }
    Txt {
        visible: op.review
        text: qsTranslate("OperationView", "Marvin will check the original values, apply each step in order and verify the result. Decide by ") + (
                  op.plan.expires ? new Date(op.plan.expires * 1000).toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"), "HH:mm:ss") :
                                    "—") + "."
        Layout.fillWidth: true
        color: Theme.muted
        size: 15
    }
    Notice {
        Layout.fillWidth: true
        visible: !!op.operation.error
        warning: true
        message: Theme.error(op.operation.error)
    }
    Disclosure {
        objectName: "planDetails"
        Layout.fillWidth: true
        title: qsTranslate("OperationView", "Plan details and fingerprint")
        Pair {
            Layout.fillWidth: true
            label: qsTranslate("OperationView", "Plan")
            value: op.plan.operation_id || "—"
        }
        Pair {
            Layout.fillWidth: true
            label: "SHA-256"
            value: op.operation.digest || "—"
        }
        Pair {
            Layout.fillWidth: true
            label: qsTranslate("OperationView", "Planned values")
            value: op.steps.map(s => s.slot + " = " + op.val(s.after)).join(", ")
        }
        Pair {
            visible: !!op.plan.rollback_of
            Layout.fillWidth: true
            label: qsTranslate("OperationView", "Original operation")
            value: op.plan.rollback_of || "—"
        }
        Pair {
            visible: !!op.operation.task_id
            Layout.fillWidth: true
            label: qsTranslate("OperationView", "Task")
            value: op.operation.task_id || "—"
        }
    }
}
