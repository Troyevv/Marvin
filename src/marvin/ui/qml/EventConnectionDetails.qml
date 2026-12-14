import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: connection
    required property var lease
    property string advice: {
        if (!lease) return qsTranslate("EventConnectionDetails", "Channel status unknown.")
        switch (lease.state) {
        case "pr_testing": return Categories.isolated() + qsTranslate("EventConnectionDetails", ". Return to production Marvin to register and send.")
        case "challenge_failed": return Categories.verification(lease)
        case "permission_error": return qsTranslate("EventConnectionDetails", "Enable Dot access and check this channel’s Gateway permission.")
        case "waiting_approval": return qsTranslate("EventConnectionDetails", "Check the proposed recipient and confirm it here.")
        case "approved": return qsTranslate("EventConnectionDetails", "If registration has stalled, ask the recipient to resume it in the existing task.")
        case "verifying": return qsTranslate("EventConnectionDetails", "Marvin is checking the proposed recipient’s response.")
        case "expired": return Categories.expired()
        case "unsubscribed": return qsTranslate("EventConnectionDetails", "Recipient unsubscribed. Reconnecting requires your consent.")
        case "revoked": return qsTranslate("EventConnectionDetails", "Consent revoked. Ask to register the existing task and confirm the address to reconnect.")
        case "restore_required":
            if (lease.approval_reason === "unreadable")
                return qsTranslate("EventConnectionDetails", "Marvin could not read the saved subscription. Check your Windows profile and register the existing task again.")
            if (lease.approval_reason === "identity_changed")
                return qsTranslate("EventConnectionDetails", "Saved subscription belongs to another device or channel. Request registration again in the existing task and confirm the recipient for this device.")
            if (lease.approval_reason === "grant_changed")
                return qsTranslate("EventConnectionDetails", "Gateway permission changed. Request registration again and confirm the recipient.")
            return qsTranslate("EventConnectionDetails", "Request registration again in the existing task and check the recipient address.")
        case "delivery_error":
        case "external_error": return qsTranslate("EventConnectionDetails", "Check the network and the last recipient response in the channel log.")
        case "idle": return qsTranslate("EventConnectionDetails", "Waiting for recipient registration. For an existing task, request connection in its chat.")
        default: return ""
        }
    }
    spacing: 5
    Txt { Layout.fillWidth: true; visible: text.length > 0; text: connection.advice; color: Theme.muted; size: 14 }
    Disclosure {
        Layout.fillWidth: true
        visible: connection.lease?.state !== "pr_testing"
        title: qsTranslate("EventConnectionDetails", "Channel status and log")
        Pair { Layout.fillWidth: true; label: qsTranslate("EventConnectionDetails", "Event"); value: connection.lease?.event_name || qsTranslate("EventConnectionDetails", "No information") }
        Pair { Layout.fillWidth: true; label: qsTranslate("EventConnectionDetails", "Current Gateway permission"); value: connection.lease?.catalog_available === true ? qsTranslate("EventConnectionDetails", "Allowed") : connection.lease?.catalog_available === false ? qsTranslate("EventConnectionDetails", "Access blocked") : qsTranslate("EventConnectionDetails", "No information") }
        Pair { Layout.fillWidth: true; label: qsTranslate("EventConnectionDetails", "Persistent consent"); value: connection.lease?.consent_saved ? qsTranslate("EventConnectionDetails", "Until revoked") : qsTranslate("EventConnectionDetails", "Not saved") }
        Pair { Layout.fillWidth: true; label: qsTranslate("EventConnectionDetails", "Active subscription"); value: connection.lease?.subscribed === true ? qsTranslate("EventConnectionDetails", "Yes") : connection.lease?.subscribed === false ? qsTranslate("EventConnectionDetails", "No") : qsTranslate("EventConnectionDetails", "No information") }
        Repeater {
            model: [[qsTranslate("EventConnectionDetails", "First registration"), "registered_at"], [qsTranslate("EventConnectionDetails", "Last renewal"), "last_renewed_at"], [qsTranslate("EventConnectionDetails", "Lease ends"), "lease_expires_at"]]
            Pair {
                required property var modelData
                Layout.fillWidth: true; label: modelData[0]
                readonly property var stamp: connection.lease?.[modelData[1]]
                value: modelData[1] === "lease_expires_at" && connection.lease?.indefinite ? qsTranslate("EventConnectionDetails", "Until revoked")
                       : stamp ? Categories.stamp(stamp * 1000) : qsTranslate("EventConnectionDetails", "No timestamp")
            }
        }
        Repeater {
            model: connection.lease?.registration || []
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: Qt.formatTime(new Date(modelData.at), "HH:mm:ss")
                value: [Categories.registration()[modelData.stage] || modelData.stage, modelData.detail, modelData.attempt].filter(Boolean).join(" · ")
            }
        }
    }
}
