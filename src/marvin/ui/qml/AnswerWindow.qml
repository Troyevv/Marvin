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
    height: Math.min(availableHeight, Math.max(170, body.naturalHeight + 155))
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
        from: panel.preferences.animations ? 0.55 : 1
        to: 1
        duration: panel.preferences.animations ? 140 : 0
    }
    Timer {
        interval: panel.preferences.duration * 1000
        running: overlay.visible && !overlay.pinned && !hover.hovered
        onTriggered: overlay.finish("expired")
    }
    Rectangle {
        id: box
        anchors.fill: parent
        radius: 12
        color: "#1e222b"
        border.color: "#424b5f"
        HoverHandler {
            id: hover
        }
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                Glyph {
                    symbol: "circuitry"
                    color: Theme.blue
                }
                Txt {
                    text: "marvin"
                    strong: true
                    size: 19
                }
                Badge {
                    text: "Ответ"
                }
                Item {
                    Layout.fillWidth: true
                }
                MarvinButton {
                    objectName: "pinAnswer"
                    glyph: "push-pin"
                    hint: overlay.pinned ? "Открепить" : "Закрепить"
                    selected: overlay.pinned
                    variant: "ghost"
                    onClicked: overlay.pinned = !overlay.pinned
                }
                MarvinButton {
                    glyph: "x"
                    hint: "Закрыть ответ"
                    variant: "ghost"
                    onClicked: overlay.finish("dismissed")
                }
            }
            Txt {
                text: panel.answer.title || ""
                strong: true
                size: 18
                Layout.fillWidth: true
                maximumLineCount: 2
                elide: Text.ElideRight
            }
            RichBody {
                id: body
                objectName: "answerMarkdown"
                Layout.fillWidth: true
                Layout.fillHeight: true
                textSize: panel.preferences.font
                markdown: panel.answer.content_markdown || ""
            }
            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: "#363c47"
            }
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: overlay.pinned ? "Закреплено" : panel.answer.id ? "Сохранено в истории" : "Предпросмотр"
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                MarvinButton {
                    objectName: "copyAnswer"
                    glyph: "copy"
                    hint: "Скопировать ответ"
                    variant: "ghost"
                    onClicked: panel.copy(panel.answer.content_markdown)
                }
                MarvinButton {
                    objectName: "openAnswerHistory"
                    glyph: "arrow-square-out"
                    text: "История"
                    typeSize: 13
                    variant: "ghost"
                    onClicked: overlay.finish("history")
                }
            }
        }
    }
}
