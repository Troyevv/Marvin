import QtQuick
import QtQuick.Layouts
import "."

Card {
    id: archive
    required property int number
    signal openReport(string body)
    property var history: ({})
    property bool expanded: false
    property int deleting: 0
    Layout.fillWidth: true; pad: 14; spacing: 9

    function reload() {
        deleting = 0
        history = panel.reviews.history(number)
    }
    onNumberChanged: { expanded = false; reload() }
    Component.onCompleted: reload()
    Connections {
        target: panel.reviews
        function onChanged() { archive.reload() }
    }
    MarvinButton {
        objectName: "historyToggle"
        text: (archive.expanded ? qsTranslate("PrHistory", "Hide history") : qsTranslate("PrHistory", "Test history")) + " · PR #" + archive.number
        count: archive.history.entries?.length || 0
        variant: "link"
        onClicked: { archive.expanded = !archive.expanded; archive.reload() }
    }
    Txt {
        Layout.fillWidth: true
        visible: !!archive.history.error
        color: Theme.danger
        text: archive.history.error || ""
    }
    ColumnLayout {
        Layout.fillWidth: true
        visible: archive.expanded && !archive.history.error
        spacing: 10
        Repeater {
            model: archive.expanded ? archive.history.entries || [] : []
            ColumnLayout {
                required property var modelData
                required property int index
                Layout.fillWidth: true
                spacing: 4
                Txt {
                    Layout.fillWidth: true; strong: true
                    text: modelData.outcome + " · " + modelData.version
                }
                Txt {
                    Layout.fillWidth: true; color: Theme.muted
                    text: modelData.freshness + " · " + modelData.revision + " · " + Theme.observationTime(modelData.date)
                }
                MarvinButton {
                    objectName: "historyReport" + index
                    text: qsTranslate("PrHistory", "Open report")
                    Accessible.name: text + " · " + modelData.version + " · " + modelData.outcome
                    onClicked: archive.openReport(panel.reviews.report(archive.number, modelData.index))
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
            }
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: archive.history.entries?.length
                  ? qsTranslate("PrHistory", "History is kept indefinitely, separately from test archives.")
                  : qsTranslate("PrHistory", "No saved tests yet.")
        }
        MarvinButton {
            objectName: "historyDelete"
            visible: !!archive.history.removable && !archive.deleting
            enabled: !panel.reviews.pendingSave
            variant: "danger"
            text: qsTranslate("PrHistory", "Delete PR history…")
            onClicked: { archive.deleting = archive.number; cancel.forceActiveFocus() }
        }
        Card {
            visible: archive.deleting > 0
            Layout.fillWidth: true; pad: 12; color: Theme.raised
            Txt { text: qsTranslate("PrHistory", "Delete history for PR #") + archive.deleting + "?"; strong: true; color: Theme.amber }
            Txt {
                Layout.fillWidth: true
                text: qsTranslate("PrHistory", "Completed decisions and reports for this PR will be deleted. Drafts and local builds will remain.")
            }
            RowLayout {
                MarvinButton {
                    id: cancel
                    objectName: "historyCancel"
                    text: qsTranslate("PrHistory", "Cancel")
                    onClicked: archive.deleting = 0
                }
                MarvinButton {
                    objectName: "historyConfirm"
                    text: qsTranslate("PrHistory", "Delete history"); variant: "danger"
                    enabled: archive.deleting === archive.number && !panel.reviews.pendingSave
                    onClicked: panel.reviews.removeCompleted(archive.deleting)
                }
            }
        }
    }
}
