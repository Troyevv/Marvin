import QtQuick
import QtQuick.Layouts
import "InitiativeView.js" as View

Rectangle {
    id: card
    property var message: ({})
    property bool pinned: false
    property bool interactive: true
    property bool realOverlay: false
    property bool presented: true
    readonly property bool initiative: message.origin === "remote_notification" && !!(message.event_id || message.discovery_id)
    readonly property bool fromDot: message.origin === "dot_reply" || initiative
    readonly property var view: message.initiative_view || ({})
    readonly property bool actionableFinding: view.finding_state === "new" && !!message.discovery_id
    readonly property bool pendingPlan: view.operation_state === "awaiting_approval" && !!message.operation_id
    readonly property var delegation: view.task
    readonly property string taskState: delegation && delegation.finished && Date.parse(message.accepted_at) >= delegation.finished*1000 ? delegation.state : "running"
    readonly property bool requiresDecision: initiative && (actionableFinding || pendingPlan)
    readonly property string categoryLabel: message.discovery_id ? qsTranslate("AnswerCard", "Finding") : message.operation_id ? qsTranslate("AnswerCard", "Proposed operation") :
        delegation ? taskState === "succeeded" ? qsTranslate("AnswerCard", "Codex result") : taskState === "running" ? qsTranslate("AnswerCard", "Codex is working") : Theme.status(taskState) + " · Codex" :
        message.priority === "critical" ? qsTranslate("AnswerCard", "Important warning") : qsTranslate("AnswerCard", "Initiative")
    readonly property color accent: requiresDecision || message.priority === "critical" ? Theme.amber : Theme.blue
    readonly property bool revealing: body.revealing
    readonly property bool interacting: body.moving
    readonly property bool hovered: hover.hovered
    readonly property bool compactChrome: (panel.overlayGeometry.maxHeight || 510) < 200
    readonly property int inset: compactChrome ? 6 : width >= 610 ? 25 : 17
    readonly property int gap: compactChrome ? 2 : 9
    readonly property real chromeHeight: 2 * inset + (discoveryActions.visible ? discoveryActions.implicitHeight + gap : 0) + (initiative ? 2 : 5) * gap + (signalStrip.visible ? signalStrip.implicitHeight : 0) + header.implicitHeight + (titleLabel.visible ? titleLabel.implicitHeight : 0) + (divider.visible ? divider.implicitHeight : 0) + (footer.visible ? footer.implicitHeight : 0)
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
    border.color: message.priority === "warning" || message.priority === "critical" ? Theme.amber : initiative ? Qt.tint(Theme.border, Qt.rgba(accent.r,accent.g,accent.b,.45)) : Theme.border
    readonly property string life: ({"open":qsTranslate("AnswerCard", "Updating"), "complete":qsTranslate("AnswerCard", "Update complete"), "error":qsTranslate("AnswerCard", "Error"), "cancelled":qsTranslate("AnswerCard", "Cancelled"), "timeout":qsTranslate("AnswerCard", "Update interrupted")})[message.stream?.state] || ""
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
            ColumnLayout {
                visible: card.fromDot; Layout.fillWidth: true; spacing: 1
                Txt { text: "Dot"; strong: true; size: 19 }
                Txt { visible: card.initiative; Layout.fillWidth: true; size: 14; color: Theme.muted
                    text: [card.categoryLabel, View.labels()[card.view.activity_category || card.message.activity_category]].filter(Boolean).join(" · ") }
            }
            Txt { visible: card.initiative && !!card.message.accepted_at; text: Theme.stamp(card.message.accepted_at); color: Theme.muted; size: 13 }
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
                hint: qsTranslate("AnswerCard", "Show now")
                variant: "ghost"
                onClicked: body.revealAll()
            }
            Action {
                enabled: card.interactive
                objectName: "pinAnswer"
                glyph: "push-pin"
                hint: card.pinned ? qsTranslate("AnswerCard", "Unpin") : qsTranslate("AnswerCard", "Pin")
                selected: card.pinned
                variant: "ghost"
                onClicked: card.pinRequested()
            }
            Action {
                enabled: card.interactive
                glyph: "x"
                hint: qsTranslate("AnswerCard", "Close response")
                variant: "ghost"
                onClicked: card.closeRequested("dismissed")
            }
        }
        SignalStage {
            id: signalStrip
            visible: !card.initiative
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
            active: visible && card.presented && !!card.message.title && (awake || card.realOverlay)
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
            visible: !card.initiative || (!!text && text !== card.message.content_markdown)
            z: 2
            text: card.message.title || ""
            strong: true
            size: card.initiative ? 16 : card.compactChrome ? 18 : card.width >= 610 ? panel.preferences.font+11 : panel.preferences.font+7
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
            dotRequest: card.message.origin === "dot_reply" ? card.message.dot_request : null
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
            visible: !card.initiative
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.border
        }
        Flow {
            id: discoveryActions
            visible: card.initiative
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 5
            MarvinButton { visible: card.actionableFinding; enabled: card.interactive; text: qsTranslate("AnswerCard", "Send to Codex"); variant: "primary"; onClicked: panel.discoveryDecision("send",card.message.discovery_id) }
            MarvinButton { visible: card.actionableFinding; enabled: card.interactive; text: qsTranslate("AnswerCard", "Not now"); onClicked: panel.discoveryDecision("defer",card.message.discovery_id) }
            MarvinButton { visible: card.pendingPlan; enabled: card.interactive; text: qsTranslate("AnswerCard", "Review plan"); variant: "primary"; onClicked: panel.reviewPlan(card.message.operation_id) }
            MarvinButton { implicitHeight: 37; enabled: card.interactive && !["rejected","unavailable"].includes(card.view.finding_state); text: qsTranslate("AnswerCard", "Details"); variant: "link"; onClicked: panel.openInitiativeMessage() }
        }
        RowLayout {
            id: footer
            visible: !card.initiative
            z: 2
            objectName: "answerFooter"
            Layout.fillWidth: true
            Txt {
                text: !card.message.id ? qsTranslate("AnswerCard", "Preview") : card.fromDot ? "Dot" : card.message.origin === "local_rule" ? qsTranslate("AnswerCard", "Local Marvin rule") :
                      card.message.origin === "remote_notification" ? qsTranslate("AnswerCard", "Notification") : card.message.source || qsTranslate("AnswerCard", "Response")
                maximumLineCount: 1; elide: Text.ElideRight
                size: 13
                color: Theme.muted
                Layout.fillWidth: true
            }
            Action {
                enabled: card.interactive
                objectName: "copyAnswer"
                glyph: "copy"
                hint: qsTranslate("AnswerCard", "Copy response")
                text: card.width>=515 ? qsTranslate("AnswerCard", "Copy") : ""
                typeSize: 13
                variant: "ghost"
                onClicked: panel.copyResponse(card.message)
            }
            Action {
                enabled: card.interactive
                objectName: "openAnswerHistory"
                glyph: "arrow-square-out"
                text: card.width >= 385 ? qsTranslate("AnswerCard", "History") : ""
                hint: qsTranslate("AnswerCard", "Open in history")
                typeSize: 13
                variant: "ghost"
                onClicked: card.closeRequested("history")
            }
        }
    }
}
