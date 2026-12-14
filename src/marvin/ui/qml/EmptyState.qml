import QtQuick
import QtQuick.Layouts

Item {
    id: empty
    required property string glyph
    required property string title
    required property string detail
    property bool filters: false
    signal resetRequested
    implicitHeight: Math.max(126, stack.implicitHeight + 36)
    ColumnLayout {
        id:stack
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 24)
        spacing: 10
        Tile { glyph: empty.glyph; ink: Theme.blue; Layout.alignment: Qt.AlignHCenter; implicitWidth: 48; implicitHeight: 48 }
        Txt { text: empty.title; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; size: 20; strong: true }
        Txt { text: empty.detail; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; size: 14; color: Theme.muted }
        MarvinButton { visible: empty.filters; Layout.alignment: Qt.AlignHCenter; text: qsTranslate("EmptyState", "Reset filters"); onClicked: empty.resetRequested() }
    }
}
