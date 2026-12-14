import QtQuick
import QtQuick.Controls.Basic

Item {
    id: diagram
    required property real popupWidth
    required property real popupHeight
    readonly property var labels: [qsTranslate("PositionPicker", "Top left"), qsTranslate("PositionPicker", "Top centre"), qsTranslate("PositionPicker", "Top right"),
        qsTranslate("PositionPicker", "Centre left"), qsTranslate("PositionPicker", "Centre"), qsTranslate("PositionPicker", "Centre right"),
        qsTranslate("PositionPicker", "Bottom left"), qsTranslate("PositionPicker", "Bottom centre"), qsTranslate("PositionPicker", "Bottom right")]
    readonly property var area: panel.overlayGeometry
    readonly property int anchorIndex: panel.preferences.anchor
    readonly property string selectedLabel: labels[anchorIndex]
    readonly property real workWidth: Math.max(1, area.areaWidth || 1920)
    readonly property real workHeight: Math.max(1, area.areaHeight || 1080)
    implicitHeight: Math.min(194, Math.max(1, width - 4) * workHeight / workWidth + 4)

    Rectangle {
        id: screen
        objectName: "placementMonitor"
        anchors.centerIn: parent
        readonly property real ratio: Math.max(0, Math.min((diagram.width - 4) / diagram.workWidth,
                                                           (diagram.height - 4) / diagram.workHeight))
        width: ratio * diagram.workWidth
        height: ratio * diagram.workHeight
        color: Theme.bg
        radius: 6
        border.color: Theme.border
        Repeater {
            model: 9
            AbstractButton {
                id: zone
                required property int index
                objectName: "anchor-" + index
                x: (index % 3) * width
                y: Math.floor(index / 3) * height
                width: screen.width / 3
                height: screen.height / 3
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                readonly property bool chosen: diagram.anchorIndex === index
                Accessible.name: diagram.labels[index]
                Accessible.role: Accessible.RadioButton
                Accessible.checked: chosen
                ToolTip.visible: hovered
                ToolTip.text: Accessible.name
                ToolTip.delay: 500
                onClicked: panel.preference("anchor", index)
                background: Rectangle {
                    anchors.fill: parent
                    anchors.margins: 2
                    radius: 4
                    color: zone.down ? Theme.pressed : zone.chosen ? Theme.selected :
                           zone.hovered || zone.visualFocus ? Theme.hover : Theme.surface
                    border.width: 1
                    border.color: zone.visualFocus || (zone.hovered && !zone.chosen) ? Theme.muted : Theme.border
                    Behavior on color { ColorAnimation { duration: Theme.motion(zone); easing.type: Theme.easing } }
                    Behavior on border.color { ColorAnimation { duration: Theme.motion(zone); easing.type: Theme.easing } }
                }
            }
        }
        Rectangle {
            id: miniature
            objectName: "placementThumbnail"
            readonly property real margin: diagram.area.margin || 0
            property real column: (diagram.anchorIndex % 3) / 2
            property real row: Math.floor(diagram.anchorIndex / 3) / 2
            Behavior on column { NumberAnimation { duration: Theme.motion(diagram, true); easing.type: Theme.easing } }
            Behavior on row { NumberAnimation { duration: Theme.motion(diagram, true); easing.type: Theme.easing } }
            width: Math.min(diagram.workWidth - 2*margin, diagram.popupWidth) * screen.ratio
            height: Math.min(diagram.workHeight - 2*margin, diagram.popupHeight) * screen.ratio
            x: margin * screen.ratio + (screen.width - 2*margin*screen.ratio - width) * column
            y: margin * screen.ratio + (screen.height - 2*margin*screen.ratio - height) * row
            radius: 3
            color: Theme.raised
            border.color: Theme.blue
            Rectangle {
                x: 2; y: 2
                width: Math.max(0, parent.width - 4); height: Math.min(5, parent.height / 6)
                radius: 1; color: Theme.blue
            }
        }
    }
}
