import QtQuick
import QtQuick.Layouts

ColumnLayout {
    property string heading
    property string value
    property string note
    property string icon: "clock"
    property color ink: Theme.text
    Layout.fillWidth: true
    Layout.alignment: Qt.AlignTop
    Layout.preferredWidth: 1
    Layout.minimumWidth: 0
    Layout.margins: steam.compact ? 4 : 10
    spacing: 5
    RowLayout {
        Layout.fillWidth: true
        spacing: 9
        Glyph {
            symbol: icon
            color: Theme.blue
            implicitWidth: 18
            implicitHeight: 18
        }
        SteamNote {
            text: heading
            strong: true
        }
    }
    SteamTitle {
        text: value
        size: steam.compact || value.length > 18 ? 21 : 29
        color: ink
    }
    SteamNote {
        text: note
    }
}
