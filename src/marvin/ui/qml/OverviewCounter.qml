import QtQuick
import QtQuick.Controls.Basic

AbstractButton {
    id: card
    required property string title
    required property string symbol
    required property string statusText
    required property int count
    required property color accent
    property bool highlighted: false
    property bool tight: false
    property int previous: -1
    property real flash: 0
    readonly property color ink: highlighted ? accent : Theme.muted
    implicitWidth: 160
    implicitHeight: tight ? 85 : 74
    padding: tight ? 7 : 10
    hoverEnabled: true
    Accessible.name: title + ", " + valueText.text + ", " + statusText
    Component.onCompleted: previous = count
    onCountChanged: {
        if (previous >= 0 && count > previous && Theme.motion(card, true)) pulse.restart()
        previous = count
    }
    background: Rectangle {
        radius: 9
        color: Qt.tint(card.hovered ? Theme.raised : Theme.surface,
                       Qt.rgba(card.ink.r, card.ink.g, card.ink.b, (card.highlighted ? .09 : 0) + .18 * card.flash))
        border.color: card.visualFocus || card.highlighted || card.flash > 0 ? card.ink : Theme.border
    }
    contentItem: Item {
        Rectangle {
            id: tile
            anchors.left: parent.left
            anchors.verticalCenter: card.tight ? undefined : parent.verticalCenter
            y: 1
            width: card.tight ? 19 : 34
            height: width; radius: 7
            color: card.tight ? "transparent" : Qt.tint(Theme.surface, Qt.rgba(card.ink.r, card.ink.g, card.ink.b, .12))
            Glyph { anchors.centerIn: parent; width: card.tight ? 17 : 21; height: width; symbol: card.symbol; color: card.ink }
        }
        Txt {
            id: caption
            anchors.left: card.tight ? parent.left : tile.right
            anchors.leftMargin: card.tight ? 0 : 9
            anchors.right: parent.right
            y: card.tight ? 23 : 0
            text: card.title
            size: card.tight ? 13 : 15
            strong: true
        }
        Txt {
            id: valueText
            anchors.left: tile.right
            anchors.leftMargin: card.tight ? 4 : 9
            y: card.tight ? -6 : caption.height - 1
            text: card.count < 0 ? "—" : String(card.count)
            size: card.tight ? 24 : 30
            strong: true
            color: card.highlighted ? card.ink : Theme.text
            scale: 1 + .08 * card.flash
            transformOrigin: Item.Left
        }
        Txt {
            anchors.left: card.tight ? parent.left : valueText.right
            anchors.leftMargin: card.tight ? 0 : 7
            anchors.right: parent.right
            y: card.tight ? caption.y + caption.height + 1 : valueText.y + valueText.height - height - 4
            text: card.statusText
            color: card.ink
            size: card.tight ? 12 : 14
        }
    }
    SequentialAnimation {
        id: pulse
        NumberAnimation { target: card; property: "flash"; to: 1; duration: 110; easing.type: Easing.OutQuad }
        NumberAnimation { target: card; property: "flash"; to: 0; duration: 230; easing.type: Easing.OutCubic }
    }
}
