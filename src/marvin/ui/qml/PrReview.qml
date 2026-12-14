import QtQuick
import QtQuick.Layouts
import "."

Card {
    id: review
    readonly property var record: panel.reviews.form
    readonly property bool done: !!record.outcome
    signal openReport(string body)
    Layout.fillWidth: true
    spacing: 10
    pad: width < 600 ? 14 : 20
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: "Пользовательская проверка"; size: 19; strong: true }
        Badge {
            visible: !review.record.error
            text: review.record.outcome || "Черновик"
            ink: text === "Принято" ? Theme.green : text === "Нужны исправления" ? Theme.amber : Theme.muted
        }
    }
    Txt {
        Layout.fillWidth: true
        visible: !!review.record.error
        text: review.record.error || ""
        color: Theme.danger
    }
    ColumnLayout {
        Layout.fillWidth: true
        visible: !!review.record.number
        spacing: 10
        Card {
            Layout.fillWidth: true; pad: 12; spacing: 4
            visible: review.record.freshness !== "current" || !!review.record.changed && !review.done
            color: Theme.raised
            Txt {
                objectName: "reviewWarning"
                visible: review.record.freshness !== "current"
                Layout.fillWidth: true; color: Theme.amber
                text: review.record.freshness === "previous"
                      ? "Новая ревизия · текущий тест продолжится на прежней сборке. Результат останется в истории."
                      : "Актуальность не подтверждена. Результат останется в истории."
            }
            Txt {
                Layout.fillWidth: true; color: Theme.amber
                visible: !!review.record.changed && !review.done
                text: "Чек-лист обновлён. Совпавшие отметки сохранены. Проверьте изменённые пункты и запишите новый итог."
            }
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: review.record.manual ? "Ручная проверка без чек-листа. Отметьте результат и опишите пройденные сценарии в общих замечаниях."
                : "Источник — раздел «Пользовательская приёмка» в описании PR."
        }
        Repeater {
            model: review.record.items || []
            ColumnLayout {
                required property var modelData
                required property int index
                Layout.fillWidth: true
                spacing: 7
                Txt {
                    Layout.fillWidth: true; strong: true
                    text: (index + 1) + ".  " + modelData.text
                }
                Choice {
                    id: mark
                    objectName: "checkMark" + index
                    Layout.preferredWidth: 188
                    Accessible.name: "Результат проверки " + (index + 1) + ". " + modelData.text
                    enabled: !review.done
                    model: review.record.marks || []
                    currentIndex: modelData.mark
                    onActivated: panel.reviews.edit(indexInPlan, currentIndex, note.text)
                    readonly property int indexInPlan: parent.index
                }
                Txt { text: "Замечание к пункту"; size: 14; color: Theme.muted }
                ReviewText {
                    id: note
                    objectName: "checkNote" + index
                    Accessible.name: "Замечание к пункту " + (index + 1) + ". " + modelData.text
                    readOnly: review.done
                    text: modelData.note
                    onTextEdited: panel.reviews.edit(parent.index, mark.currentIndex, text)
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
            }
        }
        Txt { text: "Общие замечания"; strong: true }
        ReviewText {
            objectName: "reviewNotes"
            Accessible.name: "Общие замечания"
            Layout.minimumHeight: 82
            readOnly: review.done
            text: review.record.notes || ""
            onTextEdited: panel.reviews.edit(-1, 0, text)
        }
        Txt {
            visible: !review.done
            Layout.fillWidth: true; size: 14; color: Theme.muted
            text: "Черновик сохраняется автоматически. Итог не завершает тестовую сессию."
        }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
            visible: !review.done
            MarvinButton {
                objectName: "reviewAccept"
                text: "Завершить проверку · Принято"; variant: "primary"
                enabled: panel.reviews.acceptable
                hint: "Пройдите все пункты. Для ручной проверки опишите сценарии."
                onClicked: panel.reviews.decide(0)
            }
            MarvinButton {
                objectName: "reviewReject"
                text: "Нужны исправления"
                enabled: panel.reviews.rejectable
                hint: "Добавьте замечание или отметьте непройденный пункт."
                onClicked: panel.reviews.decide(1)
            }
            MarvinButton {
                objectName: "reviewUndecided"
                text: "Завершить без решения"
                onClicked: panel.reviews.decide(2)
            }
        }
        Flow {
            visible: review.done
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
            MarvinButton {
                objectName: "reviewReport"
                text: "Отчёт для Codex"; variant: "primary"
                onClicked: review.openReport(panel.reviews.latestReport())
            }
            MarvinButton {
                objectName: "reviewRepeat"
                enabled: !panel.reviews.pendingSave
                text: "Проверить ещё раз"
                onClicked: panel.reviews.repeat()
            }
        }
    }
}
