import QtQuick
import QtQuick.Controls.Basic

ComboBox {
    id: combo
    implicitWidth: Math.max(142, implicitContentWidth + 40)
    implicitHeight: 38
    font.family: Theme.family
    font.pixelSize: 14
    palette.buttonText: Theme.text
    palette.text: Theme.text
    palette.window: Theme.surface
    contentItem: Txt {
        text: combo.displayText
        leftPadding: 10
        rightPadding: 28
        elide: Text.ElideRight
        wrapMode: Text.NoWrap
    }
    background: Rectangle {
        color: "#15171c"
        radius: 6
        border.color: combo.visualFocus ? Theme.blue : "#393e48"
    }
}
