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
    readonly property bool compact: parent.height / zoom < 480 || parent.width / zoom < 390
    readonly property bool success: message.startsWith("Сохранено") || message.startsWith("Файл доставлен")
    readonly property string file: offer?.name || chosen
    readonly property string suffix: file.match(/\.([a-z0-9]{1,5})$/i)?.[1]?.toUpperCase() || ""
    padding: compact ? 14 : 24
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
    enter: Transition {
        NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.motion(box.contentItem, true) }
    }
    background: Rectangle {
        radius: 22
        border.color: Qt.tint(Theme.border, Qt.alpha(Theme.blue, .18))
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.tint(Theme.surface, Qt.alpha(Theme.blue, .085)) }
            GradientStop { position: .58; color: Theme.surface }
        }
    }
    contentItem: ColumnLayout {
        spacing: box.compact ? 8 : 15
        Item {
            visible: !box.compact
            Layout.fillWidth: true
            Layout.preferredHeight: 94
            Rectangle {
                anchors.centerIn: parent
                width: parent.width; height: 1
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: "transparent" }
                    GradientStop { position: .5; color: Theme.blue }
                    GradientStop { position: 1; color: "transparent" }
                }
            }
            Repeater {
                model: [-1, 1]
                delegate: Rectangle {
                    required property int modelData
                    anchors.centerIn: parent
                    anchors.horizontalCenterOffset: 68 * modelData
                    width: 6; height: 6; radius: 3
                    color: Theme.blue
                }
            }
            Rectangle {
                anchors.centerIn: parent
                width: 94; height: width; radius: width/2
                color: Theme.surface
                border.color: Qt.alpha(Theme.blue, .28)
                Rectangle {
                    anchors.fill: parent; anchors.margins: 7; radius: width/2
                    color: Qt.alpha(Theme.blue, .1)
                    Glyph {
                        anchors.centerIn: parent
                        anchors.verticalCenterOffset: box.suffix ? -4 : 0
                        symbol: box.file ? "file-text" : box.stateData.active ? "arrows-clockwise" :
                            box.success ? "check-circle" : "warning"
                        color: box.success && !box.file ? Theme.green : Theme.blue
                        width: 44; height: 44
                    }
                    Rectangle {
                        visible: !!box.suffix
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom; anchors.bottomMargin: 10
                        color: Theme.blue
                        radius: 5; width: tag.implicitWidth + 14; height: 19
                        Txt { id: tag; anchors.centerIn: parent; size: 12; strong: true; color: Theme.bg; text: box.suffix }
                    }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6
            Txt {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: box.offer ? "Принять файл?" : box.chosen ? "Кому отправить?" :
                    box.success ? "Готово" : box.stateData.active ? "Передача файла" : "Передача остановлена"
                strong: true
                size: box.compact ? 19 : 23
            }
            Txt {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: box.offer ? [box.offer.label, box.offer.owner].filter(Boolean).join("  ·  ") : ""
                visible: !!box.offer
                color: Theme.blue
                elide: Text.ElideRight; maximumLineCount: 2
            }
            Txt {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: box.file || box.message
                color: box.offer ? Theme.text : Theme.muted
                maximumLineCount: box.compact ? 2 : 4
                elide: Text.ElideMiddle
            }
            Txt {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                visible: !!box.offer || (!!box.chosen && !devices.count)
                text: box.offer ? box.sizeText(box.offer.size) + "   →   Загрузки" :
                                  "Нет получателей. Проверьте связь и модуль обмена файлами."
                color: Theme.muted
                size: 14
            }
        }
        ListView {
            id: devices
            visible: !!box.chosen && !box.offer && count > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, Math.max(63, box.parent.height / box.zoom - (box.compact ? 210 : 365)))
            model: box.stateData.peers || []
            spacing: 6
            clip: true
            ScrollBar.vertical: ScrollBar {}
            delegate: MarvinButton {
                required property var modelData
                width: devices.width - (devices.contentHeight > devices.height ? 12 : 0)
                height: 62
                hint: modelData.label + " · " + modelData.owner
                Accessible.name: hint
                contentItem: RowLayout {
                    spacing: 12
                    Item {
                        Layout.preferredWidth: 34; Layout.preferredHeight: 36
                        Glyph {
                            visible: !["phone", "tablet"].includes(modelData.kind)
                            anchors.centerIn: parent; width: 26; height: 26
                            symbol: "desktop"; color: Theme.blue
                        }
                        Rectangle {
                            anchors.centerIn: parent
                            visible: ["phone", "tablet"].includes(modelData.kind)
                            width: modelData.kind === "tablet" ? 22 : 15; height: 26
                            radius: 4; color: "transparent"; border.width: 1.5; border.color: Theme.blue
                            Rectangle {
                                anchors.horizontalCenter: parent.horizontalCenter
                                anchors.bottom: parent.bottom; anchors.bottomMargin: 4
                                radius: 1; width: 6; height: 1.5; color: Theme.blue
                            }
                        }
                        Rectangle {
                            anchors.bottom: parent.bottom; anchors.right: parent.right
                            color: Theme.green; radius: 5; width: 10; height: 10
                            border.color: Theme.raised; border.width: 2
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        Txt { Layout.fillWidth: true; strong: true; text: modelData.label; wrapMode: Text.NoWrap; elide: Text.ElideRight }
                        Txt { Layout.fillWidth: true; size: 13; color: Theme.muted; text: modelData.owner; wrapMode: Text.NoWrap; elide: Text.ElideRight }
                    }
                    Glyph { symbol: "caret-right"; color: Theme.blue; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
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
            id: meter
            background: Rectangle { implicitHeight: 6; radius: 3; color: Theme.raised }
            contentItem: Item {
                implicitHeight: 6
                Rectangle {
                    height: parent.height; radius: 3; color: Theme.blue
                    width: parent.width * (meter.indeterminate ? .24 : meter.value)
                    property real phase: 0
                    x: meter.indeterminate ? phase : 0
                    SequentialAnimation on phase {
                        running: meter.indeterminate && Theme.motion(meter, true) > 0
                        loops: Animation.Infinite
                        NumberAnimation { from: 0; to: meter.availableWidth * .76; duration: 950; easing.type: Easing.InOutSine }
                        NumberAnimation { from: meter.availableWidth * .76; to: 0; duration: 950; easing.type: Easing.InOutSine }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            MarvinButton {
                Layout.fillWidth: true
                implicitHeight: 42
                visible: !!box.offer || !!box.stateData.active
                objectName: "fileDecline"
                text: box.offer ? "Отклонить" : "Отменить"
                onClicked: {
                    panel.transferFile(box.offer ? "decline" : "cancel", box.offerId)
                    box.close()
                }
            }
            MarvinButton {
                Layout.fillWidth: true
                implicitHeight: 42
                glyph: box.offer ? "download-simple" : ""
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
