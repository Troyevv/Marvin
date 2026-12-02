import QtQuick
import QtQuick.Layouts

RowLayout {
    property string title
    property string glyph
    property string subtitle: ""
    property color ink: Theme.blue
    spacing: 10
    Glyph {
        symbol: glyph
        visible: !!glyph
        color: ink
        Layout.preferredWidth: 22
        Layout.preferredHeight: 22
    }
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 3
        Txt {
            text: title
            size: 19
            strong: true
            Layout.fillWidth: true
        }
        Txt {
            visible: !!subtitle
            text: subtitle
            size: 14
            color: Theme.muted
            Layout.fillWidth: true
        }
    }
}
