import QtQuick
import QtQuick.Window

Window {
    id: notice
    objectName: "notificationWindow"
    title: Theme.profile.toUpperCase() + (isGame ? " · Полёт" : "")
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    transientParent: null
    color: "transparent"
    property int availableWidth: 360
    property var gameRecord: null
    readonly property bool isGame: gameRecord !== null
    width: isGame ? Math.min(availableWidth, 398) : Math.min(availableWidth, label.implicitWidth + 32, 360)
    height: isGame ? cockpit.implicitHeight : label.implicitHeight + 20
    function presentGame(record, duration) {
        gameRecord = record;
        hideTimer.interval = duration;
        hideTimer.restart();
        show();
    }
    function present(message) {
        gameRecord = null;
        hideTimer.interval = 2500;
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
        GameplayCard {
            id: cockpit; anchors.fill: parent; visible: notice.isGame
            overlay: true; record: notice.gameRecord || ({})
        }
        Txt {
            id: label
            visible: !notice.isGame
            x: 16; y: 10; width: Math.max(1, parent.width - 32)
            wrapMode: Text.Wrap
        }
    }
}
