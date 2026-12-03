import QtQuick
import QtQuick.Layouts

Card {
    id: guide
    property string site
    property string location
    property var controls: []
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
