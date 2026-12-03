import QtQuick
import QtQuick.Layouts

Rectangle {
    id: head
    required property string kicker
    required property string title
    required property string detail
    property string icon: "pulse"
    property color ink: Theme.blue
    default property alias instrument: slot.data
    readonly property bool narrow: width < 590
    implicitWidth: 280
    implicitHeight: Math.max(narrow ? 0 : 155, body.implicitHeight + 44)
    radius: 12
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop {
            position: 0
            color: Theme.selected
        }
        GradientStop {
            position: 0.72
            color: Theme.surface
        }
    }
    border.color: Theme.border
    DotField {
        anchors {
            right: parent.right
            top: parent.top
            bottom: parent.bottom
            margins: 1
        }
        width: Math.min(parent.width * .55, 540)
        visible: !head.narrow
        ink: head.ink
    }
    GridLayout {
        id: body
        anchors {
            left: parent.left
            right: parent.right
            verticalCenter: parent.verticalCenter
            margins: 24
        }
        columns: head.narrow ? 1 : 2
        columnSpacing: 28
        rowSpacing: 14
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8
            RowLayout {
                Glyph {
                    symbol: head.icon
                    color: head.ink
                    implicitWidth: 18
                    implicitHeight: 18
                }
                Txt {
                    text: head.kicker
                    size: 14
                    strong: true
                    color: head.ink
                }
            }
            Txt {
                Layout.fillWidth: true
                text: head.title
                size: head.narrow ? 24 : 32
                strong: true
                font.letterSpacing: -.65
            }
            Txt {
                Layout.fillWidth: true
                text: head.detail
                color: Theme.muted
                visible: !!text
            }
        }
        RowLayout {
            id: slot
            Layout.alignment: head.narrow ? Qt.AlignLeft : Qt.AlignRight
        }
    }
}
