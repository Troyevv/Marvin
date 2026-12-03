import QtQuick
import QtQuick.Layouts

RowLayout {
    property string title
    property string description
    default property alias controls: controls.data
    spacing: 14
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 4
        Txt {
            text: title
            strong: true
            size: 15
            Layout.fillWidth: true
        }
        Txt {
            text: description
            visible: !!text
            color: Theme.muted
            Layout.fillWidth: true
            size: 14
        }
    }
    RowLayout {
        id: controls
    }
}
