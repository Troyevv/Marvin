import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id: notice
    objectName: "notificationWindow"
    title: Theme.profile.toUpperCase() + (isGame ? qsTranslate("NoticeWindow", " · Flight") : "")
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | (offerVersion ? 0 : Qt.WindowTransparentForInput)
    transientParent: null
    color: "transparent"
    property int availableWidth: 360
    property var gameRecord: null
    property string offerVersion: ""
    property string offerText: ""
    function presentOffer(current, target, channel) {
        gameRecord = null
        offerText = current + "   →   " + target + "   ·   " + channel
        offerVersion = target
        hideTimer.interval = 12000
        hideTimer.restart()
        show()
    }
    readonly property bool isGame: gameRecord !== null
    width: offerVersion ? Math.min(availableWidth, 408) : isGame ? Math.min(availableWidth, 398) : Math.min(availableWidth, label.implicitWidth + 32, 360)
    height: offerVersion ? offer.implicitHeight + 32 : isGame ? cockpit.implicitHeight : label.implicitHeight + 20
    function presentGame(record, duration) {
        offerVersion = "";
        gameRecord = record;
        hideTimer.interval = duration;
        hideTimer.restart();
        show();
    }
    function present(message) {
        offerVersion = "";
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
    onVisibleChanged: if (!visible) {
        hideTimer.stop()
        offerVersion = ""
    }
    Rectangle {
        id: face
        anchors.fill: parent
        color: Theme.raised; radius: 8; border.color: Theme.border
        opacity: hideTimer.running && notice.visible ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: panel.preferences.animations ? Theme.micro : 0; easing.type: Theme.easing } }
        transform: PopupOffset { exposure: face.opacity }
        ColumnLayout {
            id: offer
            visible: !!notice.offerVersion
            x: 16; y: 16; width: parent.width - 32; spacing: 10
            Txt { Layout.fillWidth: true; text: qsTranslate("NoticeWindow", "Marvin update available"); color: Theme.blue; size: 18; strong: true }
            Txt { Layout.fillWidth: true; text: notice.offerText }
            Flow {
                Layout.fillWidth: true; spacing: 8
                MarvinButton {
                    objectName: "updateNoticeDetails"
                    text: qsTranslate("NoticeWindow", "Details"); variant: "primary"
                    onClicked: { notice.hide(); panel.openUpdates() }
                }
                MarvinButton {
                    objectName: "updateNoticeLater"
                    text: qsTranslate("NoticeWindow", "Later")
                    onClicked: { panel.updateAction("later", notice.offerVersion); notice.hide() }
                }
            }
        }
        GameplayCard {
            id: cockpit; anchors.fill: parent; visible: notice.isGame
            overlay: true; record: notice.gameRecord || ({})
        }
        Txt {
            id: label
            visible: !notice.isGame && !notice.offerVersion
            x: 16; y: 10; width: Math.max(1, parent.width - 32)
            wrapMode: Text.Wrap
        }
    }
}
