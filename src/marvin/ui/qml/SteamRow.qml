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
        border.color: row.visualFocus ? Theme.blue : "transparent"
        Rectangle {
            width: parent.width
            height: 1
            color: Theme.border
            anchors.bottom: parent.bottom
        }
    }
    contentItem: Item {
        RowLayout {
            id: layout
            width: Math.max(0, parent.width - 24)
            x: 12
            anchors.verticalCenter: parent.verticalCenter
            spacing: 10
        }
    }
}
