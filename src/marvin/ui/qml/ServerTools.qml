import QtQuick
import QtQuick.Layouts
import "."

GridLayout {
    id: tools
    required property var bridge
    readonly property var view: bridge.catalogue
    readonly property bool connected: view.state === "connected"
    readonly property bool blocked: ["host", "device", "access", "profile"].includes(view.reason)
    readonly property string notice: {
        switch (view.reason) {
        case "host": return qsTranslate("ServerTools", "Host key changed. Verify server and pair again.")
        case "device": return qsTranslate("ServerTools", "Server ID changed. Verify server and pair again.")
        case "access": return qsTranslate("ServerTools", "Server denied access. Check PC registration and both clocks. Pair again.")
        case "profile": return qsTranslate("ServerTools", "Could not open the saved connection in this Windows profile.")
        case "openssh": return qsTranslate("ServerTools", "Install the Windows OpenSSH Client feature. Marvin will retry automatically.")
        }
        if (connected) return ""
        if (view.state === "connecting") return qsTranslate("ServerTools", "Checking connection and fetching catalogue…")
        if (view.state === "reconnecting") return qsTranslate("ServerTools", "Restoring connection…")
        return (view.state === "degraded" ? qsTranslate("ServerTools", "Server catalogue temporarily unavailable. ") : "") +
            qsTranslate("ServerTools", "Automatic reconnection · interval ") + view.retry + qsTranslate("ServerTools", " s. Local modules running.")
    }
    function choose(device) {
        bridge.device = device
        bridge.query = ""
        search.text = ""
        bridge.page = 0
        bridge.read(false)
    }
    property bool removing: false
    property bool revoking: false
    columns: bridge.compact ? 1 : 2
    columnSpacing: 18
    rowSpacing: 16

    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 350
        Layout.alignment: Qt.AlignTop
        spacing: 15
        RowLayout {
            Layout.fillWidth: true
            Glyph { symbol: "stack"; color: Theme.blue; Layout.preferredWidth: 34; Layout.preferredHeight: 34 }
            ColumnLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "Marvin Server"; size: 14; color: Theme.muted }
                Txt {
                    Layout.fillWidth: true
                    text: tools.view.label === "Marvin Server" ? qsTranslate("ServerTools", "Server catalogue") : (tools.view.label || "")
                    strong: true
                    size: 19
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: qsTranslate("ServerTools", "Status") }
            Badge {
                objectName: "server-state"
                text: ({connected: qsTranslate("ServerTools", "Connected"), connecting: qsTranslate("ServerTools", "Connection"), offline: qsTranslate("ServerTools", "Offline"),
                        degraded: qsTranslate("ServerTools", "Limited"), reconnecting: qsTranslate("ServerTools", "Retrying")})[tools.view.state] || qsTranslate("ServerTools", "Offline")
                ink: tools.connected ? Theme.green : tools.blocked ? Theme.danger : Theme.amber
            }
        }
        Txt {
            Layout.fillWidth: true
            text: tools.view.observed_at ? qsTranslate("ServerTools", "Updated · ") + Theme.observationTime(tools.view.observed_at) : qsTranslate("ServerTools", "No snapshot yet")
            size: 14
            color: Theme.muted
        }
        Txt {
            Layout.fillWidth: true
            text: bridge.viaServer ? qsTranslate("ServerTools", "Local tunnel paused. Local modules running.")
                                   : qsTranslate("ServerTools", "Catalogue open. Direct tunnel retains previous settings.")
            color: Theme.muted
            size: 14
        }
        MarvinButton {
            text: qsTranslate("ServerTools", "Permissions")
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.settingsTab = 1
        }
        Repeater {
            model: tools.view.devices || []
            delegate: Card {
                required property var modelData
                Layout.fillWidth: true
                pad: 12
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; strong: true; text: modelData.label }
                    Badge {
                        objectName: "server-this-device"
                        visible: modelData.device_id === tools.view.client_id
                        text: qsTranslate("ServerTools", "This device")
                        ink: Theme.blue
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    color: tools.connected && modelData.online ? Theme.green : Theme.muted
                    text: !tools.connected ? qsTranslate("ServerTools", "Last snapshot") : modelData.online ?
                        qsTranslate("ServerTools", "Online · tools ") + modelData.tools : qsTranslate("ServerTools", "Offline")
                }
                MarvinButton {
                    text: bridge.device === modelData.device_id ? qsTranslate("ServerTools", "Catalogue open") : qsTranslate("ServerTools", "Open folder")
                    variant: "link"
                    objectName: "server-catalogue-" + modelData.device_id
                    enabled: !bridge.busy && modelData.online && bridge.device !== modelData.device_id
                    onClicked: tools.choose(modelData.device_id)
                }
                Disclosure {
                    Layout.fillWidth: true
                    title: qsTranslate("ServerTools", "Information")
                    Txt { Layout.fillWidth: true; text: modelData.device_id; size: 13 }
                    Txt { Layout.fillWidth: true; text: modelData.last_seen ? Theme.observationTime(modelData.last_seen) : qsTranslate("ServerTools", "Never connected"); size: 13 }
                }
            }
        }
        Disclosure {
            Layout.fillWidth: true
            title: qsTranslate("ServerTools", "Technical information")
            objectName: "server-details"
            Txt { Layout.fillWidth: true; text: qsTranslate("ServerTools", "Server ID"); size: 14; color: Theme.muted }
            Txt { Layout.fillWidth: true; text: tools.view.server_id || "—"; size: 14 }
            Txt { Layout.fillWidth: true; text: qsTranslate("ServerTools", "This PC · ") + (tools.view.client || "—"); size: 14; color: Theme.muted }
            Txt { Layout.fillWidth: true; text: tools.view.client_id || "—"; size: 14 }
        }
        Disclosure {
            Layout.fillWidth: true
            title: qsTranslate("ServerTools", "Connection settings")
            objectName: "server-settings"
            expanded: tools.blocked
            onExpandedChanged: { tools.removing = false; tools.revoking = false }
            Entry {
                id: rename
                Layout.fillWidth: true
                visible: !!tools.view.link
                placeholderText: qsTranslate("ServerTools", "New name for this PC")
                maximumLength: 48
            }
            MarvinButton {
                visible: !!tools.view.link
                enabled: !!rename.text.trim() && tools.connected && !bridge.working
                text: qsTranslate("ServerTools", "Rename")
                onClicked: bridge.request("server_rename", {label: rename.text.trim()})
            }
            Txt {
                Layout.fillWidth: true
                text: qsTranslate("ServerTools", "Enable standalone mode to unpair. If offline, revoke access in the server console.")
                size: 14
                color: Theme.muted
            }
            MarvinButton {
                text: qsTranslate("ServerTools", "Pair again")
                visible: !tools.removing && !bridge.viaServer
                enabled: !bridge.working
                onClicked: bridge.wizard(true)
            }
            MarvinButton {
                visible: !!tools.view.link && !tools.removing && !bridge.viaServer
                text: tools.revoking ? qsTranslate("ServerTools", "Confirm revocation") : qsTranslate("ServerTools", "Unpair device")
                variant: "danger"
                enabled: tools.connected && !bridge.working
                onClicked: {
                    if (tools.revoking) bridge.request("server_revoke")
                    tools.revoking = !tools.revoking
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: tools.revoking
                color: Theme.amber
                text: qsTranslate("ServerTools", "The server will revoke access for this PC. Profile and data will remain.")
            }
            MarvinButton {
                visible: tools.revoking
                text: qsTranslate("ServerTools", "Cancel")
                onClicked: tools.revoking = false
            }
            MarvinButton {
                objectName: "server-remove"
                visible: !tools.removing && !tools.revoking && !bridge.viaServer
                text: qsTranslate("ServerTools", "Remove local connection")
                variant: "danger"
                onClicked: tools.removing = true
            }
            Txt {
                visible: tools.removing
                Layout.fillWidth: true
                color: Theme.amber
                text: qsTranslate("ServerTools", "Remove connection and snapshot only on this PC? Server access will remain active.")
            }
            RowLayout {
                visible: tools.removing
                MarvinButton {
                    objectName: "server-forget"
                    enabled: !bridge.busy
                    text: qsTranslate("ServerTools", "Delete")
                    variant: "danger"
                    onClicked: bridge.request("server_forget")
                }
                MarvinButton { text: qsTranslate("ServerTools", "Cancel"); onClicked: tools.removing = false }
            }
        }
    }

    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 700
        Layout.alignment: Qt.AlignTop
        spacing: 14
        MarvinButton {
            visible: !!bridge.device
            objectName: "server-catalogue-back"
            text: qsTranslate("ServerTools", "Server catalogue", "alternative 1")
            variant: "link"
            enabled: !bridge.busy
            onClicked: tools.choose("")
        }
        RowLayout {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: bridge.device ? qsTranslate("ServerTools", "Device tools") : qsTranslate("ServerTools", "Server tools")
                subtitle: qsTranslate("ServerTools", "Source · ") + (bridge.device ? (tools.view.source || qsTranslate("ServerTools", "Offline")) : tools.view.label || "Marvin Server")
            }
            MarvinButton {
                objectName: "server-refresh"
                glyph: "arrows-clockwise"
                spinning: !!tools.view.refreshing || ["connecting", "reconnecting"].includes(tools.view.state)
                enabled: !spinning && !tools.blocked && !bridge.busy
                text: spinning ? qsTranslate("ServerTools", "Update") : qsTranslate("ServerTools", "Refresh")
                onClicked: bridge.read(true)
            }
        }
        Rectangle {
            visible: !tools.connected
            Layout.fillWidth: true
            implicitHeight: message.implicitHeight + 24
            radius: 8
            color: Qt.rgba(message.color.r, message.color.g, message.color.b, .06)
            border.color: Qt.rgba(message.color.r, message.color.g, message.color.b, .28)
            Txt {
                id: message
                anchors.fill: parent
                anchors.margins: 12
                objectName: "server-notice"
                color: tools.blocked ? Theme.danger : Theme.amber
                text: (tools.view.observed_at ? qsTranslate("ServerTools", "Showing an outdated snapshot. ") : "") + tools.notice
            }
        }
        Entry {
            id: search
            visible: !!tools.view.total
            objectName: "server-search"
            Layout.fillWidth: true
            maximumLength: 100
            placeholderText: qsTranslate("ServerTools", "Search by title, description or tool name")
            Accessible.name: qsTranslate("ServerTools", "Search catalogue")
            onTextChanged: debounce.restart()
            Timer {
                id: debounce
                interval: 180
                onTriggered: {
                    if (bridge.busy) { restart(); return }
                    bridge.query = search.text
                    bridge.page = 0
                    bridge.read(false)
                }
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !tools.view.count && !!tools.view.observed_at
            text: tools.view.unavailable ? qsTranslate("ServerTools", "Selected device catalogue unavailable.") : tools.view.total ? qsTranslate("ServerTools", "No matches. Change your search.") : qsTranslate("ServerTools", "No available tools in this catalogue yet.")
            color: Theme.muted
        }
        Repeater {
            model: tools.view.items || []
            delegate: ColumnLayout {
                id: row
                required property var modelData
                property bool opened: false
                Layout.fillWidth: true
                spacing: 9
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        Txt { Layout.fillWidth: true; text: row.modelData.title; strong: true; size: 16 }
                        Txt {
                            Layout.fillWidth: true
                            size: 14
                            color: Theme.muted
                            text: row.modelData.description
                            maximumLineCount: row.opened ? 100 : 2
                            elide: Text.ElideRight
                        }
                    }
                    Badge {
                        text: row.modelData.effect === "read" ? qsTranslate("ServerTools", "Read") : qsTranslate("ServerTools", "Modify")
                        ink: row.modelData.effect === "read" ? Theme.green : Theme.amber
                    }
                    MarvinButton {
                        variant: "link"
                        hint: (row.opened ? qsTranslate("ServerTools", "Collapse ") : qsTranslate("ServerTools", "Details · ")) + row.modelData.title
                        glyph: row.opened ? "caret-down" : "caret-right"
                        onClicked: row.opened = !row.opened
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: row.opened
                    size: 14
                    text: (row.modelData.source_description ? row.modelData.source_description + "\n" : "") +
                          row.modelData.name + qsTranslate("ServerTools", "\nPermissions · ") + row.modelData.permissions.join(", ") +
                          qsTranslate("ServerTools", "\nParameters · ") + (row.modelData.inputs.join(", ") || qsTranslate("ServerTools", "none"))
                }
            }
        }
        RowLayout {
            visible: bridge.page > 0 || !!tools.view.more
            Layout.fillWidth: true
            MarvinButton {
                enabled: !bridge.busy && bridge.page > 0
                glyph: "caret-left"
                hint: qsTranslate("ServerTools", "Previous page")
                onClicked: { bridge.page--; bridge.read(false) }
            }
            Txt { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: qsTranslate("ServerTools", "Page ") + (bridge.page + 1) + qsTranslate("ServerTools", " · total ") + tools.view.count }
            MarvinButton {
                enabled: !bridge.busy && !!tools.view.more
                glyph: "caret-right"
                hint: qsTranslate("ServerTools", "Next page")
                onClicked: { bridge.page++; bridge.read(false) }
            }
        }
    }
}
