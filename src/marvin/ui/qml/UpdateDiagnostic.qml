import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: details
    required property string report
    property string accessibleTitle: "Диагностика обновления"
    property bool expanded: false
    property string feedback: ""
    onReportChanged: feedback = ""
    Layout.fillWidth: true
    Flow {
        Layout.fillWidth: true; spacing: 8
        MarvinButton {
            objectName: "toggleUpdateDiagnostic"
            text: details.expanded ? "Скрыть сведения" : "Технические сведения"
            variant: "link"
            onClicked: details.expanded = !details.expanded
        }
        MarvinButton {
            objectName: "copyUpdateDiagnostic"
            text: "Скопировать диагностику"
            variant: "link"
            onClicked: {
                details.expanded = true
                details.feedback = panel.copyUpdateDiagnostic(details.report)
                    ? "Диагностика скопирована" : "Буфер недоступен. Выделите текст вручную."
            }
        }
    }
    Txt { Layout.fillWidth: true; visible: !!details.feedback; text: details.feedback; color: Theme.blue }
    TextArea {
        objectName: "updateDiagnosticText"
        visible: details.expanded
        Layout.fillWidth: true
        text: details.report
        Accessible.name: details.accessibleTitle
        textFormat: TextEdit.PlainText
        readOnly: true
        selectByMouse: true
        persistentSelection: true
        activeFocusOnTab: true
        wrapMode: TextEdit.Wrap
        color: Theme.text
        font.family: Theme.family
        font.pixelSize: 14
        padding: 12
        background: Rectangle { radius: 6; color: Theme.bg; border.color: parent.activeFocus ? Theme.blue : Theme.border }
    }
}
