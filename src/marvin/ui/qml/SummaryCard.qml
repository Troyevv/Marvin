import QtQuick
import QtQuick.Layouts

Card {
    id: summary
    property string title
    property string value
    property string glyph
    property color ink: Theme.blue
    pad: 14
    RowLayout {
        Layout.fillWidth: true
        spacing: 12
        Tile {
            glyph: summary.glyph
            ink: summary.ink
            implicitWidth: 38
            implicitHeight: 38
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Txt {
                text: summary.value
                strong: true
                size: 23
                Layout.fillWidth: true
            }
            Txt {
                text: summary.title
                color: Theme.muted
                size: 14
                Layout.fillWidth: true
            }
        }
    }
}
