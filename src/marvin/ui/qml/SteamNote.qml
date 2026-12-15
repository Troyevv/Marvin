import QtQuick
import QtQuick.Layouts

Txt {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    size: 13
    color: Theme.muted
    visible: !!text
}
