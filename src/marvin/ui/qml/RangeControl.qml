import QtQuick
import QtQuick.Controls.Basic

Slider {
    id: slider
    implicitHeight: 24
    horizontalPadding: 7
    live: true
    background: Rectangle {
        x: slider.leftPadding
        y: (slider.height - height) / 2
        width: slider.availableWidth
        height: 4
        radius: 2
        color: "#343944"
        Rectangle {
            width: parent.width * slider.visualPosition
            height: parent.height
            radius: 2
            color: Theme.blue
        }
    }
    handle: Rectangle {
        x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
        y: (slider.height - height) / 2
        implicitWidth: 14
        implicitHeight: 14
        radius: 7
        color: slider.pressed ? Qt.lighter(Theme.blue,1.12) : Theme.blue
        border.color: slider.visualFocus ? Theme.text : "#9db4f1"
    }
}
