import QtQuick
import QtQuick.Layouts

RowLayout {
    property alias title: heading.text
    property alias subtitle: sub.text
    default property alias actions: trailing.data
    spacing: 14
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 6
        Txt {
            id: heading
            size: 30
            strong: true
            font.letterSpacing: -.7
            Layout.fillWidth: true
        }
        Txt {
            id: sub
            visible: !!text
            color: Theme.muted
            Layout.fillWidth: true
        }
    }
    RowLayout {
        id: trailing
    }
}
