import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

ColumnLayout {
    id: line
    required property var entry
    signal picked()
    spacing: 3
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    RowLayout {
        Layout.fillWidth: true; spacing: 10
        Txt { text: line.entry.at ? Qt.formatDateTime(new Date(line.entry.at*1000),"HH:mm") : "—"; size: 14; color: Theme.muted }
        Glyph { symbol: View.icons[line.entry.kind]; color: Theme.blue; Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
        Txt { Layout.fillWidth: true; Layout.minimumWidth: 0; text: line.entry.title || ""; maximumLineCount: 2; elide: Text.ElideRight }
        StatusLabel { visible: line.width >= 460 && !!line.entry.status; Layout.maximumWidth: line.width * .32; label: line.entry.status || ""; ink: Theme.stateInk(line.entry.state) }
        MarvinButton { glyph: "caret-right"; variant: "ghost"; hint: qsTranslate("ActivityRow", "Details"); implicitHeight: 30; onClicked: line.picked() }
    }
    StatusLabel { visible: line.width < 460 && !!line.entry.status; Layout.fillWidth: true; Layout.leftMargin: 46; label: line.entry.status || ""; ink: Theme.stateInk(line.entry.state) }
}
