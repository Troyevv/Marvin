import QtQuick
import QtQuick.Window

Window {
    id: overlay
    objectName: "answerWindow"
    title: Theme.profile.toUpperCase() + qsTranslate("AnswerWindow", " · Response")
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
    transientParent: null
    visible: false
    color: "transparent"
    property int availableHeight: 510
    property Item box: null
    function prepareCard() {
        if (!box) {
            const component = Qt.createComponent(Qt.resolvedUrl("AnswerOverlayCard.qml"), Component.PreferSynchronous, overlay)
            if (component.status === Component.Ready)
                box = component.createObject(overlay.contentItem, { host: overlay })
            if (!box)
                console.error("Could not create the answer card:", component.errorString())
            component.destroy()
        }
        return !!box
    }
    property bool pinned: !!panel.answer.persistent
    property int targetWidth: 490
    width: 490
    property int presentedWidth: targetWidth
    Behavior on presentedWidth {
        enabled: overlay.contentResize && overlay.visible && panel.preferences.animations
        NumberAnimation { duration: Theme.transition; easing.type: Easing.InOutSine }
    }
    readonly property int controlMinimum: box ? box.controlMinimum : 0
    property int presentedHeight: box ? box.boundedHeight(availableHeight) : availableHeight
    opacity: panel.preferences.opacity / 100
    property bool contentResize: false
    Behavior on presentedHeight {
        enabled: (overlay.contentResize || (overlay.presented && !!panel.answer.id && panel.preferences.typingEnabled)) && overlay.visible && panel.preferences.animations
        NumberAnimation { duration: Theme.transition; easing.type: Easing.InOutSine }
    }
    Timer { id: resizeEnd; interval: Theme.transition + 32; onTriggered: overlay.contentResize=false }
    property bool presented: false
    property string showingId: ""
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
        duration: box ? Theme.motion(box) : 0
        onFinished: panel.closeAnswer(overlay.closeReason)
    }
    onVisibleChanged: {
        if (visible) {
            if (!prepareCard()) {
                overlay.hide();
                return;
            }
            if (panel.answer.title) anim.restart();
        } else {
            presented = false;
            anim.stop();
            fadeOut.stop();
            resizeEnd.stop();
            contentResize = false;
            if (box) box.opacity = 1;
        }
    }
    onClosing: function (event) {
        event.accepted = false;
        overlay.finish("dismissed");
    }
    Connections {
        target: panel
        function onPreferencesChanged() { overlay.contentResize=false; }
        function onAnswerWillUpdate(mid) {
            if (overlay.visible && mid === overlay.showingId) overlay.contentResize = true;
        }
        function onMessageChanged() {
            if (panel.answer.title || panel.answer.id) overlay.prepareCard();
            overlay.contentResize=overlay.visible && !!panel.answer.title;
            if (overlay.contentResize) resizeEnd.restart();

            const nextId = panel.answer.id || "";
            if (nextId && nextId === overlay.showingId) return;
            overlay.presented = false;
            overlay.showingId = nextId;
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
        duration: panel.preferences.animations ? (Theme.warm ? Theme.micro : Theme.micro + 20) : 0
        easing.type: Theme.warm ? Easing.OutQuad : Easing.OutCubic
    }
    Timer {
        objectName: "answerTimer"
        interval: panel.preferences.duration * 1000
        running: !!box && overlay.visible && overlay.presented && !box.revealing && panel.answer.stream?.state !== "open" && !overlay.pinned && !box.hovered && !box.interacting
        onTriggered: overlay.finish("expired")
    }
}
