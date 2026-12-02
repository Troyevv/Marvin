import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id: overlay
    objectName: "answerWindow"
    title: Theme.profile.toUpperCase() + " · Ответ"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
    transientParent: null
    visible: false
    color: "transparent"
    property int availableHeight: 510
    property bool pinned: !!panel.answer.persistent
    width: 490
    height: box.boundedHeight(availableHeight)
    opacity: panel.preferences.opacity / 100
    property bool contentResize: false
    Behavior on height {
        enabled: overlay.contentResize && overlay.visible && panel.preferences.animations
        NumberAnimation { duration: Theme.micro; easing.type: Theme.easing }
    }
    Timer { id: resizeEnd; interval: Theme.transition; onTriggered: overlay.contentResize=false }
    property string closeReason: ""
    function finish(reason) {
        if (closeReason)
            return;
        closeReason = reason;
        fadeOut.restart();
    }
    NumberAnimation {
        id: fadeOut
        target: box
        property: "opacity"
        to: 0
        duration: Theme.motion(box)
        onFinished: panel.closeAnswer(overlay.closeReason)
    }
    onVisibleChanged: {
        if (visible && panel.answer.title) {
            anim.restart();
        } else if (!visible) {
            anim.stop();
            fadeOut.stop();
            resizeEnd.stop();
            contentResize = false;
            box.opacity = 1;
        }
    }
    onClosing: function (event) {
        event.accepted = false;
        overlay.finish("dismissed");
    }
    Connections {
        target: panel
        function onPreferencesChanged() { overlay.contentResize=false; }
        function onMessageChanged() {
            overlay.contentResize=overlay.visible && !!panel.answer.title;
            if (overlay.contentResize) resizeEnd.restart();

            fadeOut.stop();
            overlay.closeReason = "";
            overlay.pinned = !!panel.answer.persistent;
            if (overlay.visible && panel.answer.title)
                anim.restart();
        }
    }
    NumberAnimation {
        id: anim
        target: box
        property: "opacity"
        objectName: "answerEntrance"
        from: panel.preferences.animations ? 0.55 : 1
        to: 1
        duration: panel.preferences.animations ? Theme.micro : 0
        easing.type: Theme.easing
    }
    Timer {
        objectName: "answerTimer"
        interval: panel.preferences.duration * 1000
        running: overlay.visible && !overlay.pinned && !box.hovered
        onTriggered: overlay.finish("expired")
    }
    AnswerCard {
        id: box
        anchors.fill: parent
        message: panel.answer
        pinned: overlay.pinned
        onPinRequested: overlay.pinned = !overlay.pinned
        onCloseRequested: reason => overlay.finish(reason)
    }
}
