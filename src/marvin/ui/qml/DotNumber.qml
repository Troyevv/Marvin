import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

SpinBox {
    id: input
    required property string label
    Accessible.name: label
    editable: true
    implicitWidth: 116
    implicitHeight: 36
    font.family: Theme.family
    font.pixelSize: 15
    leftPadding: 31
    rightPadding: 31
    background: Rectangle {
        radius: 6
        color: Theme.bg
        border.color: input.activeFocus ? Theme.blue : Theme.border
    }
    contentItem: TextInput {
        text: input.displayText
        font: input.font
        color: Theme.text
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        readOnly: !input.editable
        validator: input.validator
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        selectionColor: Theme.selected
        selectedTextColor: Theme.text
        selectByMouse: true
    }
    down.indicator: Rectangle {
        width: 29
        height: parent.height
        radius: 5
        color: input.down.pressed ? Theme.pressed : Theme.raised
        Txt {
            anchors.centerIn: parent
            text: "−"
            color: Theme.blue
            size: 19
        }
    }
    up.indicator: Rectangle {
        x: parent.width - width
        width: 29
        height: parent.height
        radius: 5
        color: input.up.pressed ? Theme.pressed : Theme.raised
        Txt {
            anchors.centerIn: parent
            text: "+"
            color: Theme.blue
            size: 19
        }
    }
}
