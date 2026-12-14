import QtQuick
import QtQuick.Layouts

Card {
    id: tablePane
    property string title
    property var headers: []
    property string reason: ""
    property var actions: []
    property string glyph: "list-checks"
    property string stage: ""
    spacing: 16
    RowLayout {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: tablePane.title
            glyph: tablePane.glyph
        }
        Badge {
            text: tablePane.stage
            visible: !!text
            ink: Theme.amber
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: headerLine.implicitHeight + 18
        color: Theme.raised
        radius: 5
        RowLayout {
            id: headerLine
            x: 9
            y: 9
            width: parent.width - 18
            Repeater {
                model: tablePane.headers
                Txt {
                    required property string modelData
                    text: modelData
                    color: Theme.muted
                    size: 14
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.minimumHeight: 70
        spacing: 14
        Tile {
            glyph: "lock-simple"
            ink: Theme.muted
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            Txt {
                text: qsTranslate("TableSection", "Source currently unavailable")
                strong: true
                size: 16
            }
            Txt {
                text: tablePane.reason
                Layout.fillWidth: true
                color: Theme.muted
                size: 15
            }
        }
    }
    Flow {
        Layout.fillWidth: true
        Layout.preferredHeight: childrenRect.height
        visible: actions.length > 0
        spacing: 8
        Repeater {
            model: tablePane.actions
            MarvinButton {
                required property string modelData
                text: modelData
                enabled: false
            }
        }
    }
}
