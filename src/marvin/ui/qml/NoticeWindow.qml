import QtQuick
import QtQuick.Window

Window {
    id: notice
    objectName: "notificationWindow"
    title: Theme.profile.toUpperCase()
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    transientParent: null
    color: "transparent"
    property int availableWidth: 360
    width: Math.min(availableWidth, label.implicitWidth + 32, 360)
    height: label.implicitHeight + 20
    function present(message) {
        label.text = message;
        hideTimer.restart();
        show();
    }
    Timer { id: hideTimer; interval: 2500 }
    Timer {
        interval: panel.preferences.animations ? Theme.micro + 16 : 1
        running: notice.visible && !hideTimer.running
        onTriggered: notice.hide()
    }
    onVisibleChanged: if (!visible) hideTimer.stop()
    Rectangle {
        id: face
        anchors.fill: parent
        color: Theme.raised; radius: 8; border.color: Theme.border
        opacity: hideTimer.running && notice.visible ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: panel.preferences.animations ? Theme.micro : 0; easing.type: Theme.easing } }
        transform: PopupOffset { exposure: face.opacity }
        Txt {
            id: label
            x: 16; y: 10; width: Math.max(1, parent.width - 32)
            wrapMode: Text.Wrap
        }
    }
}
