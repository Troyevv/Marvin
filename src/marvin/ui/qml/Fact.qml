import QtQuick
import QtQuick.Layouts

Rectangle {
    id: fact
    property string label
    property string value
    property string glyph
    property color ink: Theme.blue
    implicitHeight: row.implicitHeight + 22
    radius: 7
    color: Qt.rgba(ink.r, ink.g, ink.b, .06)
    border.color: Qt.rgba(ink.r, ink.g, ink.b, .16)
    RowLayout {
        id: row
        x: 11
        y: 11
        width: parent.width - 22
        spacing: 9
        Glyph {
            symbol: fact.glyph
            color: fact.ink
            Layout.alignment: Qt.AlignTop
            Layout.preferredWidth: 19
            Layout.preferredHeight: 19
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            Txt {
                text: fact.label
                color: Theme.muted
                size: 13
                Layout.fillWidth: true
            }
            Txt {
                text: fact.value
                color: fact.ink
                strong: true
                size: 15
                Layout.fillWidth: true
            }
        }
    }
}
