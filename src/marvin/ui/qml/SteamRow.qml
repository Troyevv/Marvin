import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

AbstractButton {
    id: row
    default property alias contents: layout.data
    property bool chosen: false
    implicitHeight: Math.max(52, layout.implicitHeight + 18)
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    hoverEnabled: true
    background: Rectangle {
        color: row.down ? Theme.pressed : row.hovered ? Theme.hover : row.chosen ? Theme.selected : Theme.surface
        radius: 8
        Behavior on color {
            ColorAnimation {
                duration: Theme.motion(row)
                easing.type: Theme.easing
            }
        }
        border.color: row.visualFocus ? Theme.blue : "transparent"
        Rectangle {
            width: 3
            height: parent.height - 20
            radius: 1.5
            anchors.verticalCenter: parent.verticalCenter
            visible: row.chosen || row.hovered || row.visualFocus
            color: Theme.blue
            opacity: row.chosen || row.visualFocus ? 1 : .5
        }
    }
    contentItem: Item {
        RowLayout {
            id: layout
            width: Math.max(0, parent.width - 24)
            x: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: steam.compact ? 8 : 15
        }
    }
}
