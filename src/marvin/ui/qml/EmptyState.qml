import QtQuick
import QtQuick.Layouts

Item {
    id: empty
    required property string glyph
    required property string title
    required property string detail
    property bool filters: false
    signal resetRequested
    implicitHeight: filters ? 318 : 204
    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 24)
        spacing: 10
        Glyph { symbol: empty.glyph; color: Theme.muted; Layout.alignment: Qt.AlignHCenter; Layout.preferredWidth: 30; Layout.preferredHeight: 30 }
        Txt { text: empty.title; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; size: 17; strong: true }
        Txt { text: empty.detail; horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; size: 14; color: Theme.muted }
        MarvinButton { visible: empty.filters; Layout.alignment: Qt.AlignHCenter; text: "Сбросить фильтры"; onClicked: empty.resetRequested() }
    }
}
