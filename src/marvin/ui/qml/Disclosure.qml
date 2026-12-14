import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: section
    property string title: qsTranslate("Disclosure", "Technical details")
    property bool spacious: false
    property bool expanded: false
    default property alias details: inner.data
    spacing: 10
    Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.border
    }
    MarvinButton {
        objectName: section.objectName ? section.objectName + "-toggle" : ""
        Accessible.description: section.expanded ? qsTranslate("Disclosure", "Section expanded") : qsTranslate("Disclosure", "Section collapsed")
        implicitHeight: section.spacious ? 41 : 29
        typeSize: section.spacious ? 16 : 15
        text: section.title
        glyph: section.expanded ? "caret-down" : "caret-right"
        variant: "link"
        ink: expanded ? Theme.blue : Theme.muted
        hint: expanded ? qsTranslate("Disclosure", "Collapse") : qsTranslate("Disclosure", "Expand")
        onClicked: section.expanded = !section.expanded
    }
    Item {
        id: viewport
        Layout.fillWidth: true
        Layout.preferredHeight: inner.implicitHeight * reveal
        property real reveal: section.expanded ? 1 : 0
        clip: true
        Behavior on reveal { NumberAnimation { duration: Theme.motion(section,true); easing.type: Theme.easing } }
        ColumnLayout {
            id: inner
            width:parent.width
            visible:viewport.reveal>0
            enabled:section.expanded
            opacity:viewport.reveal
            spacing:9
        }
    }
}
