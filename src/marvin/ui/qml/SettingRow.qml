import QtQuick
import QtQuick.Layouts

RowLayout {
    property string title
    property int titleSize: 15
    property int descriptionSize: 14
    property string description
    default property alias controls: controls.data
    spacing: 14
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 4
        Txt {
            text: title
            strong: true
            size: titleSize
            Layout.fillWidth: true
        }
        Txt {
            text: description
            visible: !!text
            color: Theme.muted
            Layout.fillWidth: true
            size: descriptionSize
        }
    }
    RowLayout {
        id: controls
    }
}
