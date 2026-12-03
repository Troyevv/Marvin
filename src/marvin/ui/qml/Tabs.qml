import QtQuick
import QtQuick.Layouts

Item {
    id: tabs
    property var labels: []
    property var icons: []
    property var counts: []
    property bool compact: false
    property int selected: 0
    property int tabHeight: 46
    signal pick(int index)
    implicitHeight: line.implicitHeight + 2
    Rectangle {
        anchors.bottom: parent.bottom
        width: parent.width
        height: 1
        color: Theme.border
    }
    Flow {
        id: line
        width: parent.width
        spacing: 4
        Repeater {
            model: tabs.labels
            MarvinButton {
                required property int index
                required property string modelData
                implicitHeight: tabs.tabHeight
                text: modelData
                count: tabs.counts[index] ?? null
                glyph: tabs.compact ? "" : tabs.icons[index] || ""
                variant: "ghost"
                selected: tabs.selected === index
                objectName: "tab-" + index
                onClicked: tabs.pick(index)
                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 2
                    opacity: parent.selected ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: Theme.motion(tabs); easing.type: Theme.easing } }
                    color: Theme.blue
                }
            }
        }
    }
}
