import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Popup {
    id: box
    parent: Overlay.overlay
    anchors.centerIn: parent
    required property real zoom
    scale: zoom
    width: Math.min(458, parent.width / zoom - 24)
    padding: 22
    modal: true
    focus: true
    readonly property var stateData: panel.serverFiles || ({})
    readonly property var offer: stateData.incoming || null
    readonly property string offerId: offer?.id || ""
    readonly property string message: stateData.message || ""
    property string chosen: ""
    function choose() {
        if (!offer && !stateData.active) {
            chosen = panel.chooseFile()
            if (!chosen && !offer) return
        }
        open()
    }
    function sizeText(bytes) {
        if (bytes < 1024) return bytes + " Б"
        if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " КиБ"
        return (bytes / 1048576).toFixed(1) + " МиБ"
    }
    onOfferIdChanged: {
        if (offerId) {
            chosen = ""
            open()
        } else if (!chosen && !message) close()
    }
    onMessageChanged: {
        if (message) {
            chosen = ""
            if (!stateData.active || stateData.waiting) open()
        } else if (!offer && !chosen) close()
    }
    onClosed: {
        chosen = ""
        if (!stateData.active && message && !offer) panel.transferFile("dismiss", "")
    }
    background: Rectangle {
        color: Theme.surface
        radius: 16
        border.color: Theme.border
    }
    contentItem: ColumnLayout {
        spacing: 14
        Txt {
            Layout.fillWidth: true
            text: box.offer ? "Принять файл?" : box.chosen ? "Кому отправить?" : "Передача файла"
            strong: true
            size: 22
        }
        Txt {
            Layout.fillWidth: true
            text: box.offer ? [box.offer.label, box.offer.owner].filter(Boolean).join(" · ") + " · " + box.sizeText(box.offer.size) : ""
            visible: !!box.offer
            color: Theme.blue
        }
        Txt {
            Layout.fillWidth: true
            text: box.offer?.name || box.chosen || box.message
            maximumLineCount: 6
            elide: Text.ElideMiddle
        }
        Txt {
            Layout.fillWidth: true
            visible: !!box.offer || (!!box.chosen && !devices.count)
            text: box.offer ? "Файл сохранится в папке «Загрузки»." :
                              "Нет доступных устройств. Проверьте, что на втором устройстве Marvin подключён к серверу."
            color: Theme.muted
            size: 14
        }
        ListView {
            id: devices
            visible: !!box.chosen && !box.offer && count > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, Math.max(80, box.parent.height / box.zoom - 310))
            model: box.stateData.peers || []
            spacing: 6
            clip: true
            ScrollBar.vertical: ScrollBar {}
            delegate: MarvinButton {
                required property var modelData
                width: devices.width - 10
                hint: modelData.label + " · " + modelData.owner
                Accessible.name: hint
                contentItem: Txt {
                    text: parent.hint
                    wrapMode: Text.NoWrap
                    elide: Text.ElideRight
                    horizontalAlignment: Text.AlignHCenter
                }
                onClicked: {
                    panel.transferFile("send", modelData.id)
                    box.close()
                }
            }
        }
        ProgressBar {
            Layout.fillWidth: true
            visible: !!box.stateData.active
            value: (box.stateData.percent || 0) / 100
            indeterminate: visible && value === 0
        }
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            MarvinButton {
                visible: !!box.offer || !!box.stateData.active
                objectName: "fileDecline"
                text: box.offer ? "Отклонить" : "Отменить"
                onClicked: {
                    panel.transferFile(box.offer ? "decline" : "cancel", box.offerId)
                    box.close()
                }
            }
            MarvinButton {
                objectName: "fileConfirm"
                variant: box.chosen ? "normal" : "primary"
                text: box.offer ? "Принять" : box.chosen ? "Отмена" : box.stateData.active ? "Свернуть" : "Закрыть"
                property string pressedOffer: ""
                onPressed: pressedOffer = box.offerId
                onClicked: {
                    if (pressedOffer !== box.offerId) return
                    if (box.offer) panel.transferFile("accept", pressedOffer)
                    box.close()
                }
            }
        }
    }
}
