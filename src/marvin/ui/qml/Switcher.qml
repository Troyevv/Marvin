import QtQuick
import QtQuick.Controls.Basic

Switch {
    id: toggle
    property string label
    property bool large: false
    implicitWidth: large ? 54 : 38
    implicitHeight: large ? 42 : 28
    Accessible.name: label
    indicator: Rectangle {
        width: toggle.large ? 46 : 35
        height: toggle.large ? 26 : 20
        radius: height/2
        anchors.centerIn: parent
        color: toggle.checked ? Theme.blue : "#333842"
        border.color: toggle.visualFocus ? Theme.text : toggle.checked ? Theme.blue : "#444a55"
        Rectangle {
            width: parent.height - 6
            height: width
            y: 3
            x: toggle.checked ? parent.width - width - 3 : 3
            radius: width/2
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
