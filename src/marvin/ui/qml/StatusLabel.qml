import QtQuick
import QtQuick.Layouts

RowLayout {
    id: status
    required property string label
    property string glyph: "circle"
    property color ink: Theme.muted
    spacing: 5

    Glyph {
        symbol: status.glyph
        color: status.ink
        Layout.preferredWidth: 15
        Layout.preferredHeight: 15
    }
    Txt {
        Layout.fillWidth: true
        text: status.label
        color: status.ink
        size: 14
    }
}
