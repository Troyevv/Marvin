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
    indicator: Glyph {
        x: combo.width - width - 12
        y: (combo.height - height) / 2
        width: 14
        height: 14
        symbol: "caret-down"
    }
    delegate: ItemDelegate {
        required property int index
        required property var modelData
        objectName: combo.objectName + "-option-" + index
        width: combo.width
        height: 38
        highlighted: combo.highlightedIndex === index
        background: Rectangle {
            color: parent.highlighted ? "#2a3140" : Theme.surface
        }
        contentItem: Txt {
            text: String(modelData)
            leftPadding: 8
            color: index === combo.currentIndex ? Theme.blue : Theme.text
        }
    }
    popup: Popup {
        y: combo.height + 3
        width: combo.width
        padding: 3
        implicitHeight: Math.min(list.contentHeight + 6, 250)
        background: Rectangle {
            color: Theme.surface
            radius: 7
            border.color: "#3a404c"
        }
        contentItem: ListView {
            id: list
            clip: true
            model: combo.popup.visible ? combo.delegateModel : null
            currentIndex: combo.highlightedIndex
        }
    }
    background: Rectangle {
        color: "#15171c"
        radius: 6
        border.color: combo.visualFocus ? Theme.blue : "#393e48"
    }
}
