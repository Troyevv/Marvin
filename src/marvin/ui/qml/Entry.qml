import QtQuick
import QtQuick.Controls.Basic

TextField {
    id: field
    implicitWidth: 190
    implicitHeight: 38
    font.family: Theme.family
    font.pixelSize: 14
    color: Theme.text
    placeholderTextColor: Theme.muted
    leftPadding: 12
    rightPadding: 12
    selectionColor: "#536aab"
    selectByMouse: true
    background: Rectangle {
        radius: 6
        color: "#14171c"
        border.color: field.activeFocus ? Theme.blue : "#393e48"
    }
}
