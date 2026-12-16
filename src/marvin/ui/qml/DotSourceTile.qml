import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

Rectangle {
    id: tile
    required property string category
    required property var entry
    property var steamStatus
    property bool selected: false
    signal activated()
    objectName: "category-" + category
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: Categories.label(category) + " · " + stateLabel
    Accessible.onPressAction: activated()
    Keys.onSpacePressed: activated()
    Keys.onReturnPressed: activated()
    TapHandler { onTapped: tile.activated() }
    HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
    property date clock
    readonly property color ink: category === "steam" ? (Theme.warm ? "#f5b477" : "#79c9ec") : Categories.colors[category] || Theme.blue
    readonly property string stateLabel: {
        const now = clock.getTime();
        // Source coverage belongs in the detail view. Here describe the selected edition.
        if (category === "steam") {
            if (["disabled", "stopped", "disconnected", "permission_denied", "unavailable"].includes(steamStatus?.state))
                return Categories.steamState(steamStatus, now);
            if (!entry)
                return steamStatus?.state === "partial" ? "Сводки пока нет" : Categories.steamState(steamStatus, now);
        }
        return Categories.observations[Categories.observation(entry, now)];
    }
    implicitWidth: 165
    implicitHeight: Math.max(100, contents.implicitHeight + 28)
    radius: 9
    border.color: selected || activeFocus || hover.hovered ? ink : Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .27))
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop {
            position: 0
            color: Qt.tint(Theme.surface, Qt.rgba(tile.ink.r, tile.ink.g, tile.ink.b, tile.entry ? .14 : .075))
        }
        GradientStop {
            position: 1
            color: Qt.tint(Theme.surface, Qt.rgba(tile.ink.r, tile.ink.g, tile.ink.b, .045))
        }
    }
    Image {
        anchors.right: parent.right
        anchors.rightMargin: 5
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(tile.width * .34, 100)
        height: width * 2 / 3
        source: Qt.resolvedUrl("icons/dot-source-" + tile.category + ".svg")
        fillMode: Image.PreserveAspectFit
        sourceSize: Qt.size(width * Screen.devicePixelRatio * 2, height * Screen.devicePixelRatio * 2)
        mipmap: true
        opacity: tile.entry ? .98 : .72
    }
    ColumnLayout {
        id: contents
        anchors.left: parent.left
        anchors.leftMargin: 14
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width - Math.min(parent.width * .34, 100) - 22
        spacing: 7
        Txt {
            Layout.fillWidth: true
            text: Categories.label(tile.category)
            size: 17
            strong: true
        }
        Txt {
            Layout.fillWidth: true
            text: tile.stateLabel
            color: tile.entry ? tile.ink : Theme.muted
            size: 14
        }
    }
}
