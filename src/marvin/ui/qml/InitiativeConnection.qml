import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: connection
    property bool compact: false
    signal openSettings()
    objectName: "initiativeConnection"
    readonly property var snapshot: panel.dot.initiative || ({})
    readonly property var sub: snapshot.subscription
    readonly property var setup: snapshot.setup_request
    readonly property var notify: panel.grants.find(g => g.name === "dot_notify")
    readonly property bool canAsk: panel.dot.subscribed === true
    readonly property bool inFlight: !!setup && ["pending","sent","running"].includes(setup.state) && setup.expires > Date.now()/1000
    readonly property string stage: {
        if (!shell.dotEnabled || !sub) return "inactive"
        if (sub.state === "pr_testing") return "isolated"
        if (sub.state === "permission_error") return "permission"
        if (notify?.enabled === false) return "notify"
        if (sub.pending_url) return "approve"
        if (sub.state === "approved") return "approved"
        if (sub.state === "verifying") return "verify"
        if (sub.subscribed && sub.state === "registered") return "ready"
        if (sub.state === "expired") return "expired"
        if (sub.state === "challenge_failed") return "challenge"
        if (["external_error","delivery_error"].includes(sub.state)) return "delivery"
        if (inFlight) return "waiting"
        if (["restore_required","revoked","unsubscribed"].includes(sub.state)) return "recover"
        if (setup?.state === "answered") return "pending"
        if (setup) return "recover"
        return canAsk ? "ask" : "manual"
    }
    readonly property var copyText: ({
        inactive: shell.dotEnabled ? qsTranslate("InitiativeConnection", "Connection status unknown") : qsTranslate("InitiativeConnection", "Dot initiative off"),
        approved: qsTranslate("InitiativeConnection", "Address confirmed. Waiting for Dot registration."),
        permission: qsTranslate("InitiativeConnection", "Allow sharing selected events so Dot can detect changes."),
        notify: qsTranslate("InitiativeConnection", "Allow Dot notifications to see suggestions on screen."),
        approve: qsTranslate("InitiativeConnection", "Dot sent an address for proactive events. Confirm the recipient."),
        verify: qsTranslate("InitiativeConnection", "Marvin is checking the recipient connection."),
        ready: qsTranslate("InitiativeConnection", "Initiative delivery connected"),
        waiting: qsTranslate("InitiativeConnection", "Request sent to Dot. The address will appear here for confirmation."),
        ask: qsTranslate("InitiativeConnection", "Ask Dot to connect initiative."),
        manual: qsTranslate("InitiativeConnection", "Paste the instructions in Dot where you create background tasks."),
        isolated: Categories.isolated(),
        expired: Categories.expired(),
        challenge: Categories.verification(sub),
        delivery: (sub?.subscribed ? qsTranslate("InitiativeConnection", "Subscription active. ") : "") + qsTranslate("InitiativeConnection", "Last delivery failed. Check network and channel log."),
        pending: qsTranslate("InitiativeConnection", "Dot replied. Waiting for the cloud client to register the event. Check the trigger in the existing task."),
        recover: qsTranslate("InitiativeConnection", "Registration incomplete. Check the log and request registration in the existing Dot task.")
    })
    readonly property bool retry: ["expired","recover","challenge","pending"].includes(stage) && !sub?.subscribed
    readonly property int step: ["permission","notify"].includes(stage) ? 0 :
                                ["ask","manual","waiting","recover","expired","pending"].includes(stage) ? 1 : 2
    readonly property bool configuring: !["ready","inactive","isolated"].includes(stage)
    spacing: 6
    RowLayout {
        visible: connection.compact
        Layout.fillWidth: true
        spacing: 7
        StatusLabel {
            Layout.fillWidth: true
            glyph: connection.stage === "ready" ? "plugs-connected" : "plug"
            ink: connection.stage === "ready" ? Theme.green : ["recover","approve","verify","expired","challenge","delivery"].includes(connection.stage) ? Theme.amber : Theme.muted
            label: ({ready:qsTranslate("InitiativeConnection", "Initiative delivery connected"), inactive:qsTranslate("InitiativeConnection", "Initiative delivery off"),
                permission:qsTranslate("InitiativeConnection", "Initiative access blocked"), notify:qsTranslate("InitiativeConnection", "Notifications disabled"),
                approve:qsTranslate("InitiativeConnection", "Pending approval"), approved:qsTranslate("InitiativeConnection", "Awaiting Dot registration"),
                verify:qsTranslate("InitiativeConnection", "Checking connection"), waiting:qsTranslate("InitiativeConnection", "Awaiting Dot response"),
                expired:qsTranslate("InitiativeConnection", "Subscription expired"), challenge:qsTranslate("InitiativeConnection", "Recipient verification error"),
                pending:qsTranslate("InitiativeConnection", "Waiting for Dot registration"), delivery:qsTranslate("InitiativeConnection", "Delivery failed"), isolated:Categories.isolated(),
                recover:qsTranslate("InitiativeConnection", "Connection required")})[connection.stage] || qsTranslate("InitiativeConnection", "Initiative delivery disconnected")
        }
        MarvinButton {
            objectName: "overviewInitiativeSettings"
            glyph: "gear-six"; variant: "link"; text: connection.width >= 360 ? qsTranslate("InitiativeConnection", "Settings") : ""
            hint: qsTranslate("InitiativeConnection", "Open Dot initiative settings"); typeSize: 13
            onClicked: connection.openSettings()
        }
    }
    StatusLabel {
        visible: !connection.compact
        Layout.fillWidth: true
        glyph: connection.stage === "ready" ? "check-circle" : connection.retry || connection.stage === "delivery" ? "warning" : "plug"
        ink: connection.stage === "ready" ? Theme.green : connection.stage === "recover" ? Theme.amber : Theme.muted
        label: connection.configuring ? (Categories.subscriptionStates()[connection.sub?.state] || qsTranslate("InitiativeConnection", "Initiative connection")) : connection.copyText[connection.stage]
    }
    RowLayout {
        visible: connection.configuring && !connection.compact; Layout.fillWidth: true; spacing: 5
        Repeater {
            model: [qsTranslate("InitiativeConnection", "Access"),qsTranslate("InitiativeConnection", "Request"),qsTranslate("InitiativeConnection", "Check")]
            ColumnLayout {
                id: milestone
                required property int index
                required property string modelData
                Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 3
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: 3; radius: 2
                    color: milestone.index === connection.step ? Theme.blue : milestone.index < connection.step ? Theme.green : Theme.border
                }
                Txt {
                    Layout.fillWidth: true; text: milestone.modelData; size: 13
                    strong: milestone.index === connection.step
                    color: strong ? Theme.text : Theme.muted
                }
            }
        }
    }
    Txt { visible: connection.configuring && !connection.compact; Layout.fillWidth: true; size: 14; text: connection.copyText[connection.stage] || "" }
    GrantRow {
        visible: !connection.compact && ["permission","notify"].includes(connection.stage)
        Layout.fillWidth: true; grantName: connection.stage === "notify" ? "dot_notify" : "dot_proactive"
    }
    ColumnLayout {
        visible: !connection.compact && connection.stage === "approve"; Layout.fillWidth: true; spacing: 2
        Txt { text: qsTranslate("InitiativeConnection", "Recipient"); size: 13; color: Theme.muted }
        Txt { Layout.fillWidth: true; text: connection.sub?.pending_url || ""; size: 14; wrapMode: Text.WrapAnywhere }
    }
    Flow {
        visible: !connection.compact && (connection.retry || ["ask","approve","manual"].includes(connection.stage))
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 5
        MarvinButton {
            objectName: "askDotToConnect"
            visible: connection.canAsk && !connection.inFlight && (connection.stage === "ask" || connection.retry)
            enabled: !panel.dotSending
            glyph: "plug"; variant: "primary"; text: qsTranslate("InitiativeConnection", "Connect via Dot")
            onClicked: panel.dotAction("connect_initiative","",{})
        }
        EventApprovalButton {
            buttonName: "approveDotReceiver"
            visible: connection.stage === "approve"; glyph: "shield-check"; variant: "primary"; text: qsTranslate("InitiativeConnection", "Confirm address")
            approvalAction: "approve_initiative"; lease: connection.sub
        }
        MarvinButton {
            visible: connection.retry && connection.setup?.state === "answered" && !!connection.setup?.id
            text: qsTranslate("InitiativeConnection", "Dot response"); variant: "link"; onClicked: panel.messageDetails("dot:" + connection.setup.id)
        }
        MarvinButton {
            objectName: "copyDotSetup"
            visible: connection.stage === "manual" || connection.retry
            glyph: "copy"; text: qsTranslate("InitiativeConnection", "Copy instructions"); variant: connection.canAsk ? "link" : "primary"
            onClicked: panel.copyInitiativeSetup()
        }
    }
}
