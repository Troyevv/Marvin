import QtQuick
import QtQuick.Layouts

Card {
    id: guide
    property string site
    property string location
    property var controls: []
    property var rows: []
    pad: 16
    spacing: 10
    color: Theme.bg
    RowLayout {
        Layout.fillWidth: true
        Glyph { symbol: "monitor"; color: Theme.muted }
        Txt { Layout.fillWidth: true; text: guide.site; color: Theme.muted; size: 13 }
    }
    Rectangle { color: Theme.border; Layout.fillWidth: true; implicitHeight: 1 }
    Txt { text: guide.location; Layout.fillWidth: true; strong: true; size: 18 }
    Repeater {
        model: guide.rows
        RowLayout {
            required property var modelData
            Layout.fillWidth: true
            Txt { Layout.preferredWidth: Math.min(105, guide.width * 0.28); text: modelData[0]; size: 13; color: Theme.muted }
            Rectangle {
                Layout.fillWidth: true; Layout.maximumWidth: 345
                implicitHeight: field.implicitHeight + 12; color: Theme.surface; border.color: Theme.border; radius: 4
                Txt { id: field; anchors.left: parent.left; anchors.right: parent.right; anchors.margins: 8; anchors.verticalCenter: parent.verticalCenter; text: modelData[1]; size: 14 }
            }
        }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        Repeater {
            model: guide.controls
            Rectangle {
                required property string modelData
                implicitHeight: 31
                implicitWidth: label.implicitWidth + 18
                color: Theme.selected; radius: 5
                Txt { id: label; anchors.centerIn: parent; text: modelData; size: 13; color: Theme.blue }
            }
        }
    }
}
