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
    readonly property string outcome: review ? (undo ? "Восстановить прежние значения" : "Изменить тестовые значения") :
                                               ({
                                                    succeeded: undo ? "Исходные значения восстановлены" :
                                                                      "Изменения проверены",
                                                    partially_succeeded: "Выполнена часть изменений",
                                                    failed: "Не удалось завершить операцию",
                                                    cancelled: applied ? "Оставшиеся шаги отменены" :
                                                                         "Операция отменена",
                                                    expired: "Срок плана истёк",
                                                    needs_review: "Результат требует сверки",
                                                    running: "Выполняются изменения",
                                                    approved: "План подтверждён",
                                                    awaiting_approval: "Ожидается решение"
                                                })[operation.state] || Theme.status(operation.state)
    function val(v) {
        return v == null ? "Нет значения" : String(v);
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
                    text: op.review ? "Реестр Windows · " + (op.plan.elevation ? "весь компьютер" :
                                                                                 "текущий пользователь") :
                                      "Проверено шагов: " + op.applied + " из " + op.steps.length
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
            label: "Риск изменения"
            value: op.plan.elevation ? "Настройки всего компьютера" : "Настройки пользователя"
            glyph: "shield-check"
            ink: Theme.amber
        }
        Fact {
            Layout.fillWidth: true
            Layout.fillHeight: true
            label: "Повышение прав"
            value: op.review ? (op.plan.elevation ? "Потребуется согласие UAC" : "Не требуется")
                    : (op.plan.elevation ? "План требовал повышения прав" : "Повышение не требовалось")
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
            text: op.undo && op.good ? "Сохранённые значения восстановлены и проверены." : !op.review && !op.applied
                                       && ["cancelled", "failed", "expired"].includes(op.operation.state)
                                       ? "Подтверждённых изменений для отката нет." : op.undo
                                         ? "Откат восстановит сохранённые значения при совпадении текущих." :
                                           "Откат доступен отдельным планом, пока значения не изменены повторно."
            Layout.fillWidth: true
            color: Theme.muted
            size: 15
        }
    }
    SectionTitle {
        Layout.fillWidth: true
        title: op.review ? "Предлагаемые изменения" : "Шаги операции"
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
                    label: "До"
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
                    label: !op.review && op.operation.steps?.[index] !== "applied" ? "По плану" : op.undo && op.review
                                                                                     ? "Восстановить" : "После"
                    value: op.val(modelData.after)
                    ink: op.good ? Theme.green : Theme.blue
                    glyph: op.undo ? "arrows-clockwise" : "check-circle"
                }
            }
        }
    }
    Txt {
        visible: op.review
        text: "Marvin сверит исходные значения, применит шаги по порядку и перечитает результат. Одно решение до " + (
                  op.plan.expires ? new Date(op.plan.expires * 1000).toLocaleTimeString(Qt.locale("ru_RU"), "HH:mm:ss") :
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
        title: "Детали плана и отпечаток"
        Pair {
            Layout.fillWidth: true
            label: "План"
            value: op.plan.operation_id || "—"
        }
        Pair {
            Layout.fillWidth: true
            label: "SHA-256"
            value: op.operation.digest || "—"
        }
        Pair {
            Layout.fillWidth: true
            label: "Значения по плану"
            value: op.steps.map(s => s.slot + " = " + op.val(s.after)).join(", ")
        }
        Pair {
            visible: !!op.plan.rollback_of
            Layout.fillWidth: true
            label: "Исходная операция"
            value: op.plan.rollback_of || "—"
        }
        Pair {
            visible: !!op.operation.task_id
            Layout.fillWidth: true
            label: "Задача"
            value: op.operation.task_id || "—"
        }
    }
}
