import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: section
    property string title: "Технические подробности"
    property bool expanded: false
    default property alias details: inner.data
    spacing: 10
    Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.border
    }
    MarvinButton {
        text: section.title
        glyph: "caret-right"
        variant: "link"
        ink: expanded ? Theme.blue : Theme.muted
        hint: expanded ? "Свернуть" : "Раскрыть"
        onClicked: section.expanded = !section.expanded
    }
    ColumnLayout {
        id: inner
        visible: section.expanded
        Layout.fillWidth: true
        spacing: 9
    }
}
