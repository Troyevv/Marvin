import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

Popup {
    id: prompt
    required property var window
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(510, window.width - 28)
    readonly property bool compact: window.height < 440
    height: Math.min(body.implicitHeight + actions.implicitHeight + layout.spacing + 2 * padding, window.height - 20)
    padding: compact ? 13 : 20
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose

    // Keep the displayed proposal first even when another channel arrives.
    property string selected: ""
    property string lastChannel: ""
    property string notice: ""
    readonly property var offers: [
        { lease: panel.dot, action: "approve_callback", title: qsTranslate("DotConsent", "Manual requests"),
          purpose: qsTranslate("DotConsent", "The recipient will receive your questions and can send replies to Marvin.") },
        { lease: panel.dot.briefing_subscription, action: "approve_briefing", title: qsTranslate("DotConsent", "Briefing"),
          purpose: qsTranslate("DotConsent", "The recipient will receive briefing requests.") },
        { lease: panel.dot.initiative?.subscription, action: "approve_initiative", title: qsTranslate("DotConsent", "Proactive mode"),
          purpose: qsTranslate("DotConsent", "The recipient will receive selected significant events and can suggest actions.") }
    ].filter(item => item.lease?.pending_url && item.lease?.proposal_token && item.lease?.event_name)
    onOffersChanged: {
        if (offers.some(item => item.lease.proposal_token === selected)) return;
        if (selected && lastChannel) {
            const previous = [panel.dot, panel.dot.briefing_subscription, panel.dot.initiative?.subscription]
                .find(item => item?.event_name === lastChannel);
            const stage = previous?.registration?.[0]?.stage;
            if (stage === "approval.expired")
                notice = qsTranslate("DotConsent", "Dot confirmation expired. Waiting for a new request from the recipient.");
            else if (stage === "unsubscribe.complete" || previous?.state === "revoked")
                notice = qsTranslate("DotConsent", "Dot connection request withdrawn.");
        }
        selected = offers[0]?.lease.proposal_token || "";
        lastChannel = offers[0]?.lease.event_name || "";
    }
    readonly property var current: offers.find(item => item.lease.proposal_token === selected) || offers[0]
    readonly property var lease: current?.lease
    visible: !!lease && window.visible && !window.booting && !panel.decision.kind
    background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.highlight }
    contentItem: ColumnLayout {
        id: layout
        spacing: prompt.compact ? 7 : 12
        Flickable {
            id: viewport
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentHeight: body.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: MarvinScrollBar {}
            ColumnLayout {
                id: body
                width: viewport.width - 8
                spacing: layout.spacing
                RowLayout {
                    Layout.fillWidth: true
                    Tile { glyph: "shield-check"; ink: Theme.blue }
                    SectionTitle {
                        Layout.fillWidth: true
                        title: prompt.current?.title || ""
                        subtitle: qsTranslate("DotConsent", "Connect Dot") + (prompt.offers.length > 1 ? qsTranslate("DotConsent", " · Remaining ") + prompt.offers.length : "")
                    }
                }
                Txt { Layout.fillWidth: true; text: prompt.current?.purpose || "" }
                Txt { Layout.fillWidth: true; color: Theme.amber; text: Categories.approvalText(prompt.lease); size: 14 }
                Txt { text: qsTranslate("DotConsent", "Check recipient address"); strong: true }
                Txt {
                    objectName: "dotConsentAddress"
                    Layout.fillWidth: true
                    text: prompt.lease?.pending_url || ""
                    onTextChanged: viewport.contentY = 0
                    wrapMode: Text.WrapAnywhere
                    size: 14
                }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.muted
                    size: 14
                    text: prompt.lease?.permanent_grant
                        ? qsTranslate("DotConsent", "Local consent lasts until revoked while permissions remain unchanged. Lease expiry or key changes require new approval.")
                        : qsTranslate("DotConsent", "Permission applies only to this session. Delivery starts after address verification.")
                }
            }
        }
        RowLayout {
            id: actions
            Layout.fillWidth: true
            MarvinButton {
                objectName: "rejectDotReceiver"
                text: qsTranslate("DotConsent", "Deny")
                Layout.alignment: Qt.AlignBottom
                property var decision: null
                onPressed: decision = prompt.lease
                onCanceled: decision = null
                onClicked: {
                    const target = decision || prompt.lease;
                    decision = null;
                    if (target)
                        panel.dotAction("reject_receiver", target.pending_url,
                                        { event_name: target.event_name, proposal_token: target.proposal_token });
                }
            }
            Item { Layout.fillWidth: true }
            EventApprovalButton {
                buttonName: "allowDotReceiver"
                lease: prompt.lease
                approvalAction: prompt.current?.action || ""
                text: qsTranslate("DotConsent", "Allow")
                variant: "primary"
            }
        }
    }
}
