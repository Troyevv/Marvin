import QtQuick
import QtQuick.Layouts

Txt {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    size: steam.compact ? 13 : 14
    lineHeight: 1.12
    color: Theme.muted
    visible: !!text
}
