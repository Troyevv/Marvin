import QtQuick
import QtQuick.Layouts

ColumnLayout {
    spacing: 9
        Repeater {
            model: [
                [qsTranslate("TransportDetails", "Local MCP"), panel.state.mcp === "listening" ? qsTranslate("TransportDetails", "Available") : qsTranslate("TransportDetails", "Waiting")],
                [qsTranslate("TransportDetails", "Managed client"), Theme.status(shell.tunnel.process)],
                [qsTranslate("TransportDetails", "Client version"), shell.tunnel.client_version || "—"],
                [qsTranslate("TransportDetails", "Route"), Theme.status(panel.state.settings?.route?.mode)],
                [qsTranslate("TransportDetails", "Auto-connect"), panel.state.settings?.connect_at_start ? qsTranslate("TransportDetails", "On") : qsTranslate("TransportDetails", "Off")],
                [qsTranslate("TransportDetails", "Diagnostic endpoint"), shell.tunnel.admin_probe || "—"],
                [qsTranslate("TransportDetails", "Client PID"), shell.tunnel.pid || "—"],
                [qsTranslate("TransportDetails", "Proxy address"), panel.state.settings?.route?.mode === "direct" ? qsTranslate("TransportDetails", "Direct") : (panel.state.settings?.route?.host || "") + ":" + (panel.state.settings?.route?.port || "")],
                [qsTranslate("TransportDetails", "Proxy port"), Theme.status(shell.tunnel.proxy)],
                [qsTranslate("TransportDetails", "Remote transport"), shell.connectionLabel],
                [qsTranslate("TransportDetails", "Successful OpenAI poll"), Theme.observationTime(shell.tunnel.last_transport_poll)],
                [qsTranslate("TransportDetails", "ChatGPT request"), shell.tunnel.last_remote_request ? qsTranslate("TransportDetails", "Received") : qsTranslate("TransportDetails", "None yet")],
                [qsTranslate("TransportDetails", "Client diagnostic response"), Theme.status(shell.tunnel.control_plane)],
                [qsTranslate("TransportDetails", "Client readiness"), Theme.status(shell.tunnel.client_readiness)],
                [qsTranslate("TransportDetails", "Client MCP check"), Theme.status(shell.tunnel.mcp_probe)],
                [qsTranslate("TransportDetails", "Last request result"), Theme.outcome(shell.tunnel.last_remote_outcome)],
                [qsTranslate("TransportDetails", "Last request ID"), shell.tunnel.last_remote_request_id || "—"],
                [qsTranslate("TransportDetails", "Successful remote call"), Theme.observationTime(shell.tunnel.last_remote_call)],
                [qsTranslate("TransportDetails", "Successful Gateway call by any client"), Theme.observationTime(panel.state.last_call)]
            ]
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: modelData[0]
                value: modelData[1]
            }
        }
        Txt {
            visible: !!shell.tunnel.notice
            Layout.fillWidth: true
            text: shell.tunnel.notice || ""
            color: Theme.muted
        }
}
