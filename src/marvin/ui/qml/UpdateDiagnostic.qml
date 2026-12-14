import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: details
    required property string report
    property string accessibleTitle: qsTranslate("UpdateDiagnostic", "Update diagnostics")
    property bool expanded: false
    property string feedback: ""
    onReportChanged: feedback = ""
    Layout.fillWidth: true
    Flow {
        Layout.fillWidth: true; spacing: 8
        MarvinButton {
            objectName: "toggleUpdateDiagnostic"
            text: details.expanded ? qsTranslate("UpdateDiagnostic", "Hide details") : qsTranslate("UpdateDiagnostic", "Technical information")
            variant: "link"
            onClicked: details.expanded = !details.expanded
        }
        MarvinButton {
            objectName: "copyUpdateDiagnostic"
            text: qsTranslate("UpdateDiagnostic", "Copy diagnostics")
            variant: "link"
            onClicked: {
                details.expanded = true
                details.feedback = panel.copyUpdateDiagnostic(details.report)
                    ? qsTranslate("UpdateDiagnostic", "Diagnostics copied") : qsTranslate("UpdateDiagnostic", "Clipboard unavailable. Select text manually.")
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
