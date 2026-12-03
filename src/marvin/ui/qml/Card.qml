import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    default property alias items: stack.data
    property int pad: 20
    property alias spacing: stack.spacing
    property alias layout: stack
    implicitWidth: 180
    implicitHeight: stack.implicitHeight + 2 * pad
    radius: 12
    border.color: Theme.border
    color: Theme.surface
    ColumnLayout {
        id: stack
        anchors.fill: parent
        anchors.margins: card.pad
        spacing: 12
    }
}
