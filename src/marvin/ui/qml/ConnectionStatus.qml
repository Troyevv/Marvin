import QtQuick
import QtQuick.Layouts

Card {
    id: status
    property bool detailed: false
    readonly property var tunnel: shell.tunnel
    readonly property bool denied: tunnel.last_remote_outcome === "permission_denied"
    Behavior on statusInk { ColorAnimation { duration: Theme.motion(status, true); easing.type: Theme.easing } }
    property color statusInk: shell.connectionInk
    readonly property string explanation: {
        if (!panel.state.settings) return qsTranslate("ConnectionStatus", "Getting local service status…");
        if (tunnel.retry_seconds) return qsTranslate("ConnectionStatus", "Client stopped. Retry interval — ") + tunnel.retry_seconds + qsTranslate("ConnectionStatus", " s.");
        if (shell.channel === "disconnected") return qsTranslate("ConnectionStatus", "Tunnel stopped. Reconnect to resume.");
        if (shell.channel === "degraded") return tunnel.error || qsTranslate("ConnectionStatus", "The client reported a connection error.");
        if (shell.channel === "connecting") return qsTranslate("ConnectionStatus", "Client connecting.");
        if (denied) return qsTranslate("ConnectionStatus", "Last request delivered. Execution required local permission.");
        if (!panel.state.settings.tunnel_id) return qsTranslate("ConnectionStatus", "To connect, enter the Tunnel ID and key from your OpenAI organisation.");
        if (tunnel.phase === "connecting") return tunnel.client_readiness === "not_ready" ? qsTranslate("ConnectionStatus", "Client started. Readiness check pending.") : tunnel.last_transport_poll ? qsTranslate("ConnectionStatus", "Last poll is stale. Waiting for a new service response.") : (tunnel.admin_probe || "") + qsTranslate("ConnectionStatus", ". No successful polls yet.");
        if (shell.channel === "unknown") return tunnel.last_remote_request
            ? qsTranslate("ConnectionStatus", "No new channel details. Last request time is shown below.")
            : qsTranslate("ConnectionStatus", "Open diagnostics to check the route and client process.");
        return tunnel.last_remote_request ? qsTranslate("ConnectionStatus", "Ready for ChatGPT requests.") : qsTranslate("ConnectionStatus", "Tunnel ready. No ChatGPT requests this session.");
    }
    Layout.fillWidth: true
    spacing: detailed ? 14 : 8
    pad: detailed ? 20 : 14
    RowLayout {
        Layout.fillWidth: true
        Tile {
            glyph: shell.connected ? "plugs-connected" : shell.channel === "degraded" ? "warning" : "plug"
            ink: status.statusInk
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 3
            Txt {
                text: qsTranslate("ConnectionStatus", "ChatGPT connection")
                color: Theme.muted
                size: 14
            }
            Txt {
                Layout.fillWidth: true
                text: shell.connectionLabel
                strong: true
                size: 20
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        text: status.explanation
        size: 15
        color: Theme.muted
    }
    Rectangle {
        Layout.fillWidth: true
        visible: status.detailed
        implicitHeight: 1
        color: Theme.border
    }
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: qsTranslate("ConnectionStatus", "Last request")
            size: 14
            color: Theme.muted
            Layout.fillWidth: true
        }
        Txt {
            objectName: "lastRemoteRequest"
            text: status.tunnel.last_remote_request ? Theme.observationTime(status.tunnel.last_remote_request) : qsTranslate("ConnectionStatus", "None yet")
            size: 15
            strong: true
        }
    }
    MarvinButton {
        objectName: "connectionNextAction"
        visible: status.denied || (!status.detailed && !!panel.state.settings?.tunnel_id && !shell.connected)
        text: status.denied ? qsTranslate("ConnectionStatus", "Open permissions") : qsTranslate("ConnectionStatus", "Connection diagnostics")
        glyph: status.denied ? "shield-check" : "gear-six"
        variant: "normal"
        onClicked: shell.go("settings", "", status.denied ? 1 : 0)
    }
    Disclosure {
        visible: status.detailed
        Layout.fillWidth: true
        title: qsTranslate("ConnectionStatus", "Connection details")
        TransportDetails { Layout.fillWidth: true }
    }
    Txt {
        visible: !!status.tunnel.stage
        Layout.fillWidth: true
        text: status.tunnel.stage || ""
        color: Theme.blue
    }
    Notice {
        visible: !!status.tunnel.error && shell.channel !== "degraded"
        Layout.fillWidth: true
        warning: true
        message: status.tunnel.error || ""
    }
    MarvinButton {
        visible: status.detailed && (status.tunnel.process === "running" || !!status.tunnel.stage)
        objectName: "disconnectTunnel"
        text: qsTranslate("ConnectionStatus", "Disconnect and revoke access")
        glyph: "link-break"
        variant: "link"
        enabled: !panel.action
        onClicked: panel.stopAccess()
    }
}
