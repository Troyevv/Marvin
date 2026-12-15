import QtQuick
import QtQuick.Layouts

RowLayout {
    id: option
    property string title
    property string note
    property alias checked: toggle.checked
    signal changed(bool value)
    Layout.fillWidth: true
    spacing: 12
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 4
        SteamTitle {
            text: option.title
            size: 15
        }
        SteamNote {
            text: option.note
        }
    }
    Switcher {
        id: toggle
        label: option.title
        onClicked: option.changed(checked)
    }
}
