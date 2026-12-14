import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: root
    spacing: 16
    property var catalogue: ({})
    property string ticket: ""
    property string problem: ""
    property bool deferred: false
    property bool pairing: false
    property int selection: -1
    property bool confirmMode: false
    readonly property bool viaServer: !!catalogue.connected_mode
    readonly property bool showServer: selection < 0 ? viaServer : selection === 1
    readonly property bool working: busy || !!catalogue.action
    property string query: ""
    property string device: ""
    property int page: 0
    readonly property bool paired: !!catalogue.state && catalogue.state !== "unpaired"
    readonly property bool busy: ticket !== ""
    readonly property bool compact: width < 850


    function request(operation, fields) {
        if (busy) return
        problem = ""
        ticket = Date.now().toString() + "-" + Math.random().toString()
        panel.serverRequest(ticket, operation, fields || {})
    }
    function read(refresh) {
        request(refresh ? "server_refresh" : "server_catalogue", {query: query, page: page, device: device})
    }
    function wizard(open) {
        pairing = open
        device = ""
        selection = 1
        query = ""
        page = 0
        problem = ""
        if (!open) read(false)
    }
    Component.onCompleted: read(true)
    Connections {
        target: panel
        function onLanguageChanged() {
            if (root.pairing) return
            if (root.busy) root.deferred = true
            else root.read(false)
        }
        function onChanged() {
            if (root.pairing || panel.state.server_generation === undefined ||
                panel.state.server_generation === root.catalogue.generation) return
            if (root.busy) root.deferred = true
            else root.read(false)
        }
        function onServerResult(ticket, operation, result) {
            if (ticket !== root.ticket) return
            root.ticket = ""
            const again = root.deferred
            root.deferred = false
            if (result.error) {
                root.problem = result.error
                return
            }
            if (operation === "server_pair_begin" || operation === "server_pair_inspect") {
                wizardPage.item.advance(operation, result)
                return
            }
            if (operation !== "server_catalogue" && operation !== "server_refresh") root.device = ""
            root.catalogue = result
            root.page = result.page
            if (again && !root.pairing)
                Qt.callLater(root.read, false)
            if (operation === "server_pair_confirm" || operation === "server_forget") {
                root.pairing = false
                root.selection = 1
                root.query = ""
            }
        }
    }
    Card {
        Layout.fillWidth: true
        objectName: "server-mode-card"
        pad: root.compact ? 12 : 14
        spacing: 6
        GridLayout {
            columns: root.compact ? 1 : 2
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                glyph: root.viaServer ? "stack" : "plug"
                titleSize: 17
                title: qsTranslate("ServerConnection", "Connection mode")
                subtitle: root.viaServer ? qsTranslate("ServerConnection", "Via server · direct tunnel paused")
                                         : qsTranslate("ServerConnection", "Standalone · direct connection from this PC")
            }
            GridLayout {
                Layout.fillWidth: root.compact
                Layout.alignment: Qt.AlignRight
                columnSpacing: 4
                columns: root.width < 310 ? 1 : 2
                enabled: !root.working && !root.pairing
                Repeater {
                    model: [qsTranslate("ServerConnection", "Standalone"), qsTranslate("ServerConnection", "Via server")]
                    MarvinButton {
                        required property int index
                        required property string modelData
                        Layout.fillWidth: true
                        Layout.minimumWidth: implicitWidth
                        text: modelData
                        glyph: root.compact ? "" : index ? "stack" : "desktop"
                        horizontalPadding: root.compact ? 8 : 13
                        selected: root.showServer === (index === 1)
                        variant: "ghost"
                        typeSize: 14
                        objectName: "server-mode-tab-" + index
                        onClicked: { root.selection = index; root.confirmMode = false }
                    }
                }
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !!text
            color: root.catalogue.problem ? Theme.amber : Theme.muted
            text: root.catalogue.action === "check" ? qsTranslate("ServerConnection", "Checking tools via shared Gateway…")
                : root.catalogue.action ? qsTranslate("ServerConnection", "Waiting for server confirmation…")
                : root.catalogue.problem === "upgrade" ? qsTranslate("ServerConnection", "Update the server to a version supporting targeted calls before switching.")
                : root.catalogue.problem === "catalogue" ? qsTranslate("ServerConnection", "Could not refresh catalogue. Showing last known data.")
                : root.catalogue.problem === "probe" ? qsTranslate("ServerConnection", "Safe read failed. Check read permission and Gateway availability.")
                : root.catalogue.problem ? qsTranslate("ServerConnection", "Server did not confirm action. Check connection status.")
                : root.confirmMode ? (root.showServer
                    ? qsTranslate("ServerConnection", "New calls will go via the server after tool verification. Local permissions will remain.")
                    : qsTranslate("ServerConnection", "New calls will use the saved direct tunnel. Catalogue connection will remain."))
                : ""
        }
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            visible: root.showServer !== root.viaServer && !root.pairing &&
                     (!root.showServer || (root.paired && root.catalogue.link))
            MarvinButton {
                objectName: "server-switch"
                variant: "primary"
                enabled: !root.working && (!root.showServer || root.catalogue.state === "connected")
                text: root.confirmMode ? qsTranslate("ServerConnection", "Confirm") : !root.showServer ? qsTranslate("ServerConnection", "Enable standalone mode") :
                      root.catalogue.problem ? qsTranslate("ServerConnection", "Check again") : qsTranslate("ServerConnection", "Check and switch")
                onClicked: {
                    if (root.confirmMode) root.request("server_mode", {mode: root.showServer ? "server" : "standalone"})
                    root.confirmMode = !root.confirmMode
                }
            }
            MarvinButton { visible: root.confirmMode; text: qsTranslate("ServerConnection", "Cancel"); onClicked: root.confirmMode = false }
        }
    }
    ConnectionPage { Layout.fillWidth: true; visible: !root.showServer; enabled: !root.viaServer && !root.working }
    Card {
        visible: root.showServer && (!root.paired || !root.catalogue.link) && !root.pairing
        Layout.fillWidth: true
        GridLayout {
            Layout.fillWidth: true
            columns: root.compact ? 1 : 2
            SectionTitle {
                Layout.fillWidth: true
                glyph: "stack"
                title: "Marvin Server"
                subtitle: root.catalogue.state ? root.paired ? qsTranslate("ServerConnection", "Only the catalogue is connected. Confirm new access on the server.") : qsTranslate("ServerConnection", "Pair first. Mode changes after verification.")
                                          : qsTranslate("ServerConnection", "Getting connection status…")
            }
            MarvinButton {
                objectName: "server-connect"
                text: qsTranslate("ServerConnection", "Connect Marvin Server")
                variant: "primary"
                enabled: !root.busy
                onClicked: root.wizard(true)
            }
        }
    }
    Loader {
        id: wizardPage
        active: root.pairing
        visible: active
        Layout.fillWidth: true
        sourceComponent: Component { ServerPairing { bridge: root } }
    }
    Loader {
        active: root.showServer && !root.pairing && root.paired
        visible: active
        Layout.fillWidth: true
        sourceComponent: Component { ServerTools { bridge: root } }
    }
    Txt {
        visible: !!text
        Layout.fillWidth: true
        text: root.problem
        color: Theme.danger
        Accessible.role: Accessible.AlertMessage
    }
}
