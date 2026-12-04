import QtQuick

AnswerCard {
    id: box
    required property Window host
    anchors.fill: parent
    transform: PopupOffset { exposure: box.opacity }
    realOverlay: true
    presented: host.presented
    message: panel.answer
    pinned: host.pinned
    onPinRequested: host.pinned = !host.pinned
    onCloseRequested: reason => host.finish(reason)
}
