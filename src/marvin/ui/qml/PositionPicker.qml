import QtQuick
import QtQuick.Controls.Basic

Item {
    id: diagram
    required property real popupWidth
    required property real popupHeight
    readonly property var labels: ["Сверху слева", "Сверху по центру", "Сверху справа",
        "Слева по центру", "По центру", "Справа по центру",
        "Снизу слева", "Снизу по центру", "Снизу справа"]
    readonly property var area: panel.overlayGeometry
    readonly property int anchorIndex: panel.preferences.anchor
    readonly property string selectedLabel: labels[anchorIndex]
    implicitHeight: 122
    Rectangle {
        id: screen
        anchors.centerIn: parent
        readonly property real ratio: Math.min((diagram.width - 4) / (diagram.area.areaWidth || 1920),
                                               (diagram.height - 4) / (diagram.area.areaHeight || 1080))
        width: ratio * (diagram.area.areaWidth || 1920)
        height: ratio * (diagram.area.areaHeight || 1080)
        color: Theme.bg; border.color: Theme.border; radius: 5
        Repeater {
            model: 9
            AbstractButton {
                id: target
                required property int index
                objectName: "anchor-" + index
                x: (index % 3) * width; y: Math.floor(index / 3) * height
                width: screen.width / 3; height: screen.height / 3
                hoverEnabled: true
                Accessible.name: diagram.labels[index]
                Accessible.role: Accessible.RadioButton
                Accessible.checked: diagram.anchorIndex === index
                ToolTip.visible: hovered; ToolTip.text: Accessible.name; ToolTip.delay: 400
                onClicked: panel.preference("anchor", index)
                background: Rectangle {
                    anchors.fill: parent; anchors.margins: 2; radius: 3
                    color: target.hovered || target.visualFocus ? Theme.hover : "transparent"
                    border.color: target.visualFocus ? Theme.blue : "transparent"
                    Rectangle {
                        anchors.centerIn: parent
                        width: 4; height: 4; radius: 2; color: Theme.muted
                    }
                }
            }
        }
        Rectangle {
            readonly property real inset: (diagram.area.margin || 0) * screen.ratio
            width: Math.min(screen.width - 2*inset, diagram.popupWidth * screen.ratio)
            height: Math.min(screen.height - 2*inset, diagram.popupHeight * screen.ratio)
            x: inset + (screen.width-2*inset-width) * (diagram.anchorIndex % 3)/2
            y: inset + (screen.height-2*inset-height) * Math.floor(diagram.anchorIndex / 3)/2
            radius: 2; color: Theme.selected; border.color: Theme.blue
            Rectangle {
                x: 3; y: 3; width: Math.max(0, parent.width-6); height: 2; color: Theme.blue
            }
        }
    }
}
