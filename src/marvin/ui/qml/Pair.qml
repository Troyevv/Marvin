import QtQuick
import QtQuick.Layouts

RowLayout {
    property string label
    property string value
    property color ink: Theme.text
    spacing: 10
    Txt {
        text: label
        color: Theme.muted
        Layout.fillWidth: true
        Layout.preferredWidth: 120
    }
    Txt {
        text: value
        color: ink
        horizontalAlignment: Text.AlignRight
        Layout.fillWidth: true
        Layout.preferredWidth: 100
    }
}
