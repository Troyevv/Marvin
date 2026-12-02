import QtQuick
import QtQuick.Controls.Basic

ScrollBar {
    id: bar
    padding: 1
    hoverEnabled: true
    contentItem: Rectangle {
        implicitWidth: 6
        implicitHeight: 6
        radius: 3
        color: bar.pressed ? "#8593ad" : bar.hovered ? "#69788d" : "#444b58"
        opacity: bar.active || bar.hovered || bar.policy === ScrollBar.AlwaysOn ? 1 : 0
        Behavior on opacity {
            NumberAnimation {
                duration: panel.preferences.animations ? 140 : 0
            }
        }
    }
    background: Item {}
}
