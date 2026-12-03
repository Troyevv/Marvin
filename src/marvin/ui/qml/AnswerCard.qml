import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    property var message: ({})
    property bool pinned: false
    property bool interactive: true
    property bool realOverlay: false
    property bool presented: true
    readonly property bool fromDot: message.origin === "dot_reply"
    readonly property bool revealing: body.revealing
    readonly property bool interacting: body.moving
    readonly property bool hovered: hover.hovered
    readonly property bool compactChrome: (panel.overlayGeometry.maxHeight || 510) < 200
    readonly property int inset: compactChrome ? 6 : width >= 610 ? 25 : 17
    readonly property int gap: compactChrome ? 2 : 9
    readonly property real chromeHeight: 2 * inset + (discoveryActions.visible ? discoveryActions.implicitHeight + gap : 0) + 5 * gap + signalStrip.implicitHeight + header.implicitHeight + titleLabel.implicitHeight + divider.implicitHeight + footer.implicitHeight
    readonly property real naturalHeight: Math.ceil(chromeHeight + body.naturalHeight)
    readonly property int controlMinimum: Math.ceil(chromeHeight + panel.preferences.font * 1.45)
    function boundedHeight(limit) {
        const minimum = controlMinimum;
        return Math.max(minimum, panel.preferences.heightMode === "fixed" ? limit : Math.min(limit, naturalHeight));
    }
    signal pinRequested
    signal closeRequested(string reason)
    radius: 12
    color: Theme.surface
    border.color: Theme.border
    readonly property string life: ({"open":"Обновляется", "complete":"Обновление завершено", "error":"Ошибка", "cancelled":"Отменено", "timeout":"Обновление прервано"})[message.stream?.state] || ""
    component Action: MarvinButton {
        implicitHeight: card.compactChrome ? 28 : 37
    }
    HoverHandler {
        id: hover
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: card.inset
        spacing: card.gap
        RowLayout {
            id: header
            z: 2
            objectName: "answerHeader"
            Layout.fillWidth: true
            DotMark { visible: card.fromDot; implicitWidth: 32; implicitHeight: 32 }
            Txt { visible: card.fromDot; text: "Dot"; strong: true; size: 19 }
            Brand { visible: !card.fromDot; implicitWidth: card.compactChrome ? 92 : 122; implicitHeight: card.compactChrome ? 22 : 29 }
            Rectangle {
                visible: !!card.life; width: 5; height: 5; radius: Theme.warm ? 0 : 3
                color: ["error","timeout"].includes(card.message.stream?.state) ? Theme.amber : Theme.blue
            }
            Txt {
                visible: !!card.life && card.width>385; text: card.life; size: 13; color: Theme.muted
            }
            Item {
                Layout.fillWidth: true
            }
            Action {
                visible: card.revealing
                objectName: "revealAnswer"
                glyph: "fast-forward"
                hint: "Показать сразу"
                variant: "ghost"
                onClicked: body.revealAll()
            }
            Action {
                enabled: card.interactive
                objectName: "pinAnswer"
                glyph: "push-pin"
                hint: card.pinned ? "Открепить" : "Закрепить"
                selected: card.pinned
                variant: "ghost"
                onClicked: card.pinRequested()
            }
            Action {
                enabled: card.interactive
                glyph: "x"
                hint: "Закрыть ответ"
                variant: "ghost"
                onClicked: card.closeRequested("dismissed")
            }
        }
        SignalStage {
            id: signalStrip
            objectName: "answerSignal"
            z: 2
            Layout.fillWidth: true; implicitHeight: card.compactChrome ? 24 : 28
            Layout.preferredHeight: implicitHeight
            Layout.minimumHeight: implicitHeight; Layout.maximumHeight: implicitHeight
            strip: true; integrated: true; compact: true; showCaption: false; allowSound: false
            readonly property string eventKey: (card.message.id || card.message.title || "") + "/" +
                (card.message.stream?.revision || 0) + "/" + (card.message.stream?.state || "")
            readonly property bool receiving: card.message.stream?.state === "open"
            readonly property bool failed: ["error","timeout","cancelled"].includes(card.message.stream?.state) || (card.fromDot && card.message.dot_request?.state !== "answered")
            property bool awake: false
            property bool impulse: false
            active: card.presented && !!card.message.title && (awake || card.realOverlay)
            calm: !awake && !receiving && !card.revealing
            mode: failed ? "alert" : receiving && impulse ? "work" : "idle"
            energy: impulse ? 1.65 : receiving || card.revealing ? 1.15 : failed ? .62 : .48
            signalColor: card.message.stream?.state === "error" ? Theme.danger : failed ? Theme.amber : Theme.blue
            fadeColor: card.color
            function observe() {
                decay.stop(); rest.stop();
                awake = exposed && card.presented && !!card.message.title && panel.preferences.animations;
                impulse = awake;
                if (awake) decay.start();
            }
            readonly property bool readyToPaint: card.presented && exposed
            onReadyToPaintChanged: observe()
            onEventKeyChanged: observe()
            Connections {
                target: panel
                function onPreferencesChanged() {
                    if (!panel.preferences.animations) {
                        decay.stop(); rest.stop(); signalStrip.awake=false; signalStrip.impulse=false;
                    } else if (signalStrip.receiving && signalStrip.readyToPaint) signalStrip.awake=true;
                }
            }
            Timer { id: decay; interval: signalStrip.receiving ? 520 : 850; onTriggered: {
                signalStrip.impulse=false;
                if (!signalStrip.receiving) rest.start();
            } }
            Timer { id: rest; interval: 680; onTriggered: signalStrip.awake=false }
        }
        Txt {
            id: titleLabel
            z: 2
            text: card.message.title || ""
            strong: true
            size: card.compactChrome ? 18 : card.width >= 610 ? panel.preferences.font+11 : panel.preferences.font+7
            font.letterSpacing: -.45
            Layout.fillWidth: true
            maximumLineCount: card.compactChrome ? 1 : 2
            elide: Text.ElideRight
        }
        RichBody {
            id: body
            objectName: "answerMarkdown"
            Layout.fillWidth: true
            Layout.minimumHeight: 0
            Layout.fillHeight: true
            textSize: panel.preferences.font
            rich: card.message.rich_response || ({})
            dotRequest: card.fromDot ? card.message.dot_request : null
            liveDelivery: card.realOverlay && !!card.message.id
            resumed: card.message.delivery === "displayed"
            animateDelivery: liveDelivery && panel.preferences.animations && panel.preferences.typingEnabled
            presented: card.presented
            messageKey: card.message.id || ""
            markdown: card.message.content_markdown || ""
            streamDetail: card.message.stream?.detail || ""
        }
        Rectangle {
            id: divider
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.border
        }
        Flow {
            id: discoveryActions
            visible: !!card.message.discovery_id
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 5
            MarvinButton { enabled: card.interactive; text: "Отправить Codex"; onClicked: panel.discoveryDecision("send",card.message.discovery_id) }
            MarvinButton { enabled: card.interactive; text: "Не сейчас"; onClicked: panel.discoveryDecision("defer",card.message.discovery_id) }
            MarvinButton { enabled: card.interactive; text: "Подробнее"; onClicked: panel.openDiscovery(card.message.discovery_id) }
        }
        RowLayout {
            id: footer
            z: 2
            objectName: "answerFooter"
            Layout.fillWidth: true
            Txt {
                text: !card.message.id ? "Предпросмотр" : card.fromDot ? "Dot" : card.message.origin === "local_rule" ? "Локальное правило Marvin" :
                      card.message.discovery_id ? "Dot · Находка" : card.message.event_id ? ("Dot · " + card.message.initiative_reason) :
                      card.message.origin === "remote_notification" ? "Удалённое уведомление MCP" : "MCP · " + (card.message.source || "Ответ")
                maximumLineCount: 1; elide: Text.ElideRight
                size: 13
                color: Theme.muted
                Layout.fillWidth: true
            }
            Action {
                enabled: card.interactive
                objectName: "copyAnswer"
                glyph: "copy"
                hint: "Скопировать ответ"
                text: card.width>=515 ? "Копировать" : ""
                typeSize: 13
                variant: "ghost"
                onClicked: panel.copyResponse(card.message)
            }
            Action {
                enabled: card.interactive
                objectName: "openAnswerHistory"
                glyph: "arrow-square-out"
                text: card.width >= 385 ? "История" : ""
                hint: "Открыть в истории"
                typeSize: 13
                variant: "ghost"
                onClicked: card.closeRequested("history")
            }
        }
    }
}
