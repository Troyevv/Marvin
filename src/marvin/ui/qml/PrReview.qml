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
        Txt { Layout.fillWidth: true; text: qsTranslate("PrReview", "User testing"); size: 19; strong: true }
        Badge {
            visible: !review.record.error
            text: review.record.outcome || qsTranslate("PrReview", "Draft")
            ink: text === qsTranslate("PrReview", "Received") ? Theme.green : text === qsTranslate("PrReview", "Changes required") ? Theme.amber : Theme.muted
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
                      ? qsTranslate("PrReview", "New revision · testing continues on the previous build. The result stays in History.")
                      : qsTranslate("PrReview", "Revision unconfirmed. Result stays in History.")
            }
            Txt {
                Layout.fillWidth: true; color: Theme.amber
                visible: !!review.record.changed && !review.done
                text: qsTranslate("PrReview", "Checklist updated. Matching ticks retained. Review changed items and record a new verdict.")
            }
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: review.record.manual ? qsTranslate("PrReview", "Manual test without a checklist. Record the result and describe scenarios in general comments.")
                : qsTranslate("PrReview", "From the user acceptance section of the PR description.")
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
                    Accessible.name: qsTranslate("PrReview", "Test result ") + (index + 1) + ". " + modelData.text
                    enabled: !review.done
                    model: review.record.marks || []
                    currentIndex: modelData.mark
                    onActivated: panel.reviews.edit(indexInPlan, currentIndex, note.text)
                    readonly property int indexInPlan: parent.index
                }
                Txt { text: qsTranslate("PrReview", "Item comment"); size: 14; color: Theme.muted }
                ReviewText {
                    id: note
                    objectName: "checkNote" + index
                    Accessible.name: qsTranslate("PrReview", "Item comment ") + (index + 1) + ". " + modelData.text
                    readOnly: review.done
                    text: modelData.note
                    onTextEdited: panel.reviews.edit(parent.index, mark.currentIndex, text)
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
            }
        }
        Txt { text: qsTranslate("PrReview", "General comments"); strong: true }
        ReviewText {
            objectName: "reviewNotes"
            Accessible.name: qsTranslate("PrReview", "General comments")
            Layout.minimumHeight: 82
            readOnly: review.done
            text: review.record.notes || ""
            onTextEdited: panel.reviews.edit(-1, 0, text)
        }
        Txt {
            visible: !review.done
            Layout.fillWidth: true; size: 14; color: Theme.muted
            text: qsTranslate("PrReview", "Draft saved automatically. A verdict leaves the test session running.")
        }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
            visible: !review.done
            MarvinButton {
                objectName: "reviewAccept"
                text: qsTranslate("PrReview", "Finish review · Accepted"); variant: "primary"
                enabled: panel.reviews.acceptable
                hint: qsTranslate("PrReview", "Complete all items. For manual testing, describe scenarios.")
                onClicked: panel.reviews.decide(0)
            }
            MarvinButton {
                objectName: "reviewReject"
                text: qsTranslate("PrReview", "Changes required")
                enabled: panel.reviews.rejectable
                hint: qsTranslate("PrReview", "Add a comment or mark a failed item.")
                onClicked: panel.reviews.decide(1)
            }
            MarvinButton {
                objectName: "reviewUndecided"
                text: qsTranslate("PrReview", "Finish without verdict")
                onClicked: panel.reviews.decide(2)
            }
        }
        Flow {
            visible: review.done
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
            MarvinButton {
                objectName: "reviewReport"
                text: qsTranslate("PrReview", "Report for Codex"); variant: "primary"
                onClicked: review.openReport(panel.reviews.latestReport())
            }
            MarvinButton {
                objectName: "reviewRepeat"
                enabled: !panel.reviews.pendingSave
                text: qsTranslate("PrReview", "Test again")
                onClicked: panel.reviews.repeat()
            }
        }
    }
}
