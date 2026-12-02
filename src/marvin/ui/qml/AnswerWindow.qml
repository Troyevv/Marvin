import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id: overlay
    objectName: "answerWindow"
    title: "Marvin · Ответ"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
    transientParent: null
    visible: false
    color: "transparent"
    property int availableHeight: 510
    property bool pinned: !!panel.answer.persistent
    width: 490
    height: Math.min(availableHeight, Math.max(170, box.naturalHeight))
    opacity: panel.preferences.opacity / 100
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
        duration: panel.preferences.animations ? 120 : 0
        onFinished: panel.closeAnswer(overlay.closeReason)
    }
    onClosing: function (event) {
        event.accepted = false;
        overlay.finish("dismissed");
    }
    Connections {
        target: panel
        function onMessageChanged() {
            fadeOut.stop();
            overlay.closeReason = "";
            overlay.pinned = !!panel.answer.persistent;
            if (panel.answer.title)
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
        duration: panel.preferences.animations ? 140 : 0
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
