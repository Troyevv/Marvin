import QtQuick
import QtQuick.Controls.Basic

Switch {
    id: toggle
    property string label
    implicitWidth: 38
    implicitHeight: 28
    Accessible.name: label
    indicator: Rectangle {
        width: 35
        height: 20
        radius: 10
        anchors.centerIn: parent
        color: toggle.checked ? Theme.blue : "#333842"
        border.color: toggle.visualFocus ? Theme.text : toggle.checked ? Theme.blue : "#444a55"
        Rectangle {
            width: 14
            height: 14
            y: 3
            x: toggle.checked ? 17 : 3
            radius: 7
            color: toggle.checked ? "#f3f6ff" : "#a5adba"
            Behavior on x {
                NumberAnimation {
                    duration: Theme.motion(toggle); easing.type: Theme.easing
                }
            }
        }
    }
    contentItem: Item {}
    opacity: enabled ? 1 : .5
}
