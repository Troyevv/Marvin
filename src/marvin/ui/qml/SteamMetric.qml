import QtQuick
import QtQuick.Layouts

Card {
    property string heading
    property string value
    property string note
    property string icon: "clock"
    property color ink: Theme.text
    Layout.fillWidth: true
    Layout.fillHeight: true
    Layout.minimumWidth: 0
    pad: 14
    spacing: 6
    RowLayout {
        Layout.fillWidth: true
        Glyph {
            symbol: icon
            color: Theme.blue
            implicitWidth: 16
            implicitHeight: 16
        }
        SteamNote {
            text: heading
        }
    }
    SteamTitle {
        text: value
        size: 24
        color: ink
    }
    SteamNote {
        text: note
    }
}
