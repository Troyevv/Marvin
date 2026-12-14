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
        text: (archive.expanded ? "Скрыть историю" : "История приёмки") + " · PR #" + archive.number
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
                    text: "Открыть отчёт"
                    Accessible.name: text + " · " + modelData.version + " · " + modelData.outcome
                    onClicked: archive.openReport(panel.reviews.report(archive.number, modelData.index))
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.border }
            }
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: archive.history.entries?.length
                  ? "История хранится без срока и отдельно от тестовых архивов."
                  : "Сохранённых проверок пока нет."
        }
        MarvinButton {
            objectName: "historyDelete"
            visible: !!archive.history.removable && !archive.deleting
            enabled: !panel.reviews.pendingSave
            variant: "danger"
            text: "Удалить историю PR…"
            onClicked: { archive.deleting = archive.number; cancel.forceActiveFocus() }
        }
        Card {
            visible: archive.deleting > 0
            Layout.fillWidth: true; pad: 12; color: Theme.raised
            Txt { text: "Удалить историю PR #" + archive.deleting + "?"; strong: true; color: Theme.amber }
            Txt {
                Layout.fillWidth: true
                text: "Завершённые решения и отчёты этого PR будут удалены. Черновики и локальные сборки сохранятся."
            }
            RowLayout {
                MarvinButton {
                    id: cancel
                    objectName: "historyCancel"
                    text: "Отмена"
                    onClicked: archive.deleting = 0
                }
                MarvinButton {
                    objectName: "historyConfirm"
                    text: "Удалить историю"; variant: "danger"
                    enabled: archive.deleting === archive.number && !panel.reviews.pendingSave
                    onClicked: panel.reviews.removeCompleted(archive.deleting)
                }
            }
        }
    }
}
