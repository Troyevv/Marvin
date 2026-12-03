import QtQuick
import QtQuick.Layouts

Card {
    property string message
    property bool warning: false
    pad: 14
    color: warning ? "#2c2821" : "#1e2534"
    border.color: warning ? "#4b4030" : "#353d51"
    RowLayout {
        Layout.fillWidth: true
        spacing: 11
        Glyph {
            symbol: warning ? "warning" : "info"
            color: warning ? Theme.amber : Theme.blue
        }
        Txt {
            text: message
            Layout.fillWidth: true
            color: warning ? "#dec398" : "#b4c4e2"
        }
    }
}
