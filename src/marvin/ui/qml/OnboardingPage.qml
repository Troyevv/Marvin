import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: wizard
    objectName: "onboardingPage"
    spacing: 16
    readonly property var saved: panel.state.settings || ({})
    readonly property var check: panel.state.connection_check || ({})
    readonly property var steps: ["welcome", "account", "key", "connecting", "plugin", "test", "ready"]
    readonly property var groups: [qsTranslate("OnboardingPage", "This PC"), qsTranslate("OnboardingPage", "Connection"), qsTranslate("OnboardingPage", "Plugin"), qsTranslate("OnboardingPage", "Check")]
    readonly property var groupMap: [0, 1, 1, 1, 2, 3, 3]
    property string step: "welcome"
    onStepChanged: if (step !== "key") key.clear()
    property string completion: ""
    property bool leaving: false
    property bool checkedLocally: false
    property bool replacing: false
    property string routeMode: "direct"
    readonly property bool online: shell.connected && !shell.tunnel.error
    readonly property bool readAllowed: panel.grants.some(g => g.name === "read" && g.enabled)
    readonly property bool changing: !!saved.tunnel_id && saved.tunnel_id !== number.text.trim()
    readonly property string prompt: qsTranslate("OnboardingPage", "Use Marvin’s marvin_get_status tool to check this PC and list the running modules.")
    readonly property var titles: ({
        welcome: qsTranslate("OnboardingPage", "Set up Marvin"), account: qsTranslate("OnboardingPage", "Create a connection for this PC"),
        key: qsTranslate("OnboardingPage", "Connect your account"), connecting: qsTranslate("OnboardingPage", "Checking connection"),
        plugin: qsTranslate("OnboardingPage", "Add Marvin to ChatGPT"), test: qsTranslate("OnboardingPage", "Send your first request"), ready: qsTranslate("OnboardingPage", "Setup complete")
    })
    readonly property var hints: ({
        welcome: qsTranslate("OnboardingPage", "Connect ChatGPT or start using Marvin on this PC."),
        account: qsTranslate("OnboardingPage", "In your browser, open your OpenAI organisation and the ChatGPT workspace where you’ll use Marvin."),
        key: qsTranslate("OnboardingPage", "The ID identifies the connection. The key lets this PC use it."),
        connecting: qsTranslate("OnboardingPage", "Marvin is checking the client and connection to OpenAI."),
        plugin: online ? qsTranslate("OnboardingPage", "Marvin is ready for requests. Add it to your workspace.") : qsTranslate("OnboardingPage", "Open your ChatGPT workspace. Tool discovery requires an active connection."),
        test: qsTranslate("OnboardingPage", "Verify that the chat response came from this PC."),
        ready: completion === "connected" ? qsTranslate("OnboardingPage", "You received a response from this Marvin in ChatGPT.") : qsTranslate("OnboardingPage", "Local features are ready. You can connect later in Settings.")
    })
    function visit(destination) { panel.setupStep(destination, "visit") }
    function openSite(url) { panel.link(url) }
    function restore() {
        const p = panel.state.onboarding || {};
        step = ["active", "paused"].includes(p.mode) ? (p.step || "welcome") : "welcome";
        number.text = saved.tunnel_id || "";
        routeMode = saved.route?.mode || "direct";
        host.text = saved.route?.host || "127.0.0.1";
        port.text = String(saved.route?.port || 1080);
        if (step === "test") visit("test");
    }
    Component.onCompleted: restore()
    Connections {
        target: panel
        function onSetupMoved(value) {
            if (value.mode === "paused" && wizard.leaving) { shell.go("overview"); return; }
            wizard.step = value.step;
            wizard.completion = value.mode;
            wizard.checkedLocally = value.local_ready;
            headline.forceActiveFocus();
        }
        function onConnectionSaved() {
            key.clear();
            if (shell.visible) wizard.visit("connecting");
            else panel.setupStep("key", "pause");
        }
    }
    Connections {
        target: shell
        function onVisibleChanged() {
            if (!shell.visible) {
                key.clear();
                if (wizard.step === "connecting") panel.setupStep("key", "pause");
            }
        }
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        Repeater {
            model: wizard.groups
            Rectangle {
                required property int index
                required property string modelData
                readonly property bool current: index === wizard.groupMap[wizard.steps.indexOf(wizard.step)]
                implicitWidth: group.implicitWidth + 18; implicitHeight: 30
                color: current ? Theme.selected : Theme.bg; radius: 6
                border.color: current ? Theme.blue : Theme.border
                Txt { id: group; anchors.centerIn: parent; text: (index+1) + "  " + modelData; size: 13; color: current ? Theme.blue : Theme.muted }
            }
        }
    }
    LanguageChoice { visible: wizard.step === "welcome"; Layout.maximumWidth: 960 }
    Heading { id: headline; Layout.fillWidth: true; title: wizard.titles[wizard.step]; subtitle: wizard.hints[wizard.step] }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; spacing: 14
        visible: wizard.step === "welcome"
        Notice { Layout.fillWidth: true; visible: !!message; warning: true; message: panel.state.onboarding?.problem || "" }
        MarvinButton { visible: !!panel.state.onboarding?.problem; text: qsTranslate("OnboardingPage", "Restart setup"); onClicked: panel.setupStep("welcome", "restart") }
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "System"); value: panel.state.onboarding?.system || qsTranslate("OnboardingPage", "Checking…") }
        Notice { Layout.fillWidth: true; visible: !!panel.state.onboarding?.unsupported_windows; warning: true; message: qsTranslate("OnboardingPage", "Connection components require Windows 10 or 11 x64.") }
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "Application"); value: panel.state.pid ? qsTranslate("OnboardingPage", "Running") : qsTranslate("OnboardingPage", "Checking…") }
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "Storage"); value: panel.state.sqlite ? qsTranslate("OnboardingPage", "Open") : qsTranslate("OnboardingPage", "Checking…") }
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "Connection service"); value: panel.state.mcp === "listening" ? qsTranslate("OnboardingPage", "Ready") : qsTranslate("OnboardingPage", "Checking…") }
        Disclosure {
            Layout.fillWidth: true; title: qsTranslate("OnboardingPage", "Additional Windows features")
            Txt { Layout.fillWidth: true; text: panel.state.helper?.message || qsTranslate("OnboardingPage", "Checking component…") }
            MarvinButton { visible: !!panel.state.helper?.retry; text: panel.state.helper?.state === "optional" ? qsTranslate("OnboardingPage", "Install component") : qsTranslate("OnboardingPage", "Check again"); onClicked: panel.retryHelper() }
        }
        Flow {
            Layout.fillWidth: true; spacing: 12
            MarvinButton { objectName: "startSetupChat"; text: qsTranslate("OnboardingPage", "Connect ChatGPT"); variant: "primary"; enabled: !panel.action && !!panel.state.settings && !panel.state.onboarding?.unsupported_windows; onClicked: wizard.visit(wizard.online ? "plugin" : "account") }
            MarvinButton { objectName: "finishSetupLocal"; text: qsTranslate("OnboardingPage", "Use on this PC"); enabled: !panel.action; onClicked: panel.setupStep("ready", "local") }
        }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "account"
        Txt { Layout.fillWidth: true; strong: true; text: qsTranslate("OnboardingPage", "1. Check ChatGPT access") }
        Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Open plugins in your workspace. Look for Add custom MCP server under “+”. If missing, check your account and workspace permissions.") }
        MarvinButton { text: qsTranslate("OnboardingPage", "Open plugins"); glyph: "arrow-square-out"; onClicked: wizard.openSite("https://chatgpt.com/plugins") }
        Txt { Layout.fillWidth: true; strong: true; text: qsTranslate("OnboardingPage", "2. Create a tunnel in OpenAI Platform") }
        SetupGuide { Layout.fillWidth: true; site: "platform.openai.com"; location: "Tunnels · Create tunnel"; rows: [["Name", "Marvin"], ["Workspace", qsTranslate("OnboardingPage", "Your ChatGPT workspace")]]; controls: ["Create tunnel"] }
        Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Select Create tunnel and name it Marvin. Grant access to the ChatGPT workspace where you’ll create the plugin. If this PC already has a tunnel, open it. Copy its full ID starting with tunnel_. Activation may take about 30 seconds.") }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: qsTranslate("OnboardingPage", "Open tunnels"); glyph: "arrow-square-out"; onClicked: wizard.openSite("https://platform.openai.com/settings/organization/tunnels") }
            MarvinButton { objectName: "setupHasNumber"; text: qsTranslate("OnboardingPage", "I have the ID"); variant: "primary"; onClicked: wizard.visit("key") }
        }
        Disclosure {
            Layout.fillWidth: true; title: qsTranslate("OnboardingPage", "Option missing")
            Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Creating a tunnel requires Read and Manage in the OpenAI organisation. Using it requires Read and Use. Business admins and owners can create plugins. Enterprise and Edu admins can also delegate this permission.") }
            Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Pro supports reading. For Free, Go and Plus, check the web app for the option. If unavailable, return to the first screen and choose Use on this PC.") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Show annotated OpenAI form"); onClicked: wizard.openSite("https://github.com/openai/tunnel-client/blob/master/docs/permissions.md#creating-a-tunnel") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Account requirements"); onClicked: wizard.openSite("https://help.openai.com/en/articles/12584461") }
        }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "key"
        Entry { id: number; objectName: "setupTunnelNumber"; Layout.fillWidth: true; placeholderText: qsTranslate("OnboardingPage", "Connection ID · tunnel_…"); Accessible.name: qsTranslate("OnboardingPage", "Connection ID"); onTextEdited: wizard.replacing = false }
        SetupGuide { Layout.fillWidth: true; site: "platform.openai.com"; location: "API keys · Create new secret key"; rows: [["Permissions", "Restricted"], ["Tunnels", "☑ Read     ☑ Use"]]; controls: ["Create secret key"] }
        Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Choose the organisation and project. Select Create new secret key, name it Marvin and choose Restricted. Under Tunnels select Read and Use. Select Create secret key. Paste the key here. Never send it in chat.") }
        MarvinButton { text: qsTranslate("OnboardingPage", "Open API keys"); onClicked: wizard.openSite("https://platform.openai.com/settings/organization/api-keys") }
        Entry { id: key; objectName: "setupRuntimeKey"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: wizard.saved.tunnel_id && !wizard.changing ? qsTranslate("OnboardingPage", "Leave blank to use saved key") : qsTranslate("OnboardingPage", "Connection key"); Accessible.name: qsTranslate("OnboardingPage", "Connection key"); maximumLength: 4096 }
        Disclosure {
            Layout.fillWidth: true; title: qsTranslate("OnboardingPage", "Connection route")
            Choice { model: [qsTranslate("OnboardingPage", "Direct"), qsTranslate("OnboardingPage", "HTTP proxy"), "SOCKS5"]; currentIndex: ["direct", "http", "socks5"].indexOf(wizard.routeMode); onActivated: i => wizard.routeMode = ["direct", "http", "socks5"][i] }
            Entry { id: host; visible: wizard.routeMode !== "direct"; Layout.fillWidth: true; placeholderText: qsTranslate("OnboardingPage", "Proxy address"); Accessible.name: qsTranslate("OnboardingPage", "Proxy address") }
            Entry { id: port; visible: wizard.routeMode !== "direct"; placeholderText: qsTranslate("OnboardingPage", "Port"); Accessible.name: qsTranslate("OnboardingPage", "Port"); validator: IntValidator { bottom: 1; top: 65535 } }
        }
        CheckBox { visible: wizard.changing; checked: wizard.replacing; onToggled: wizard.replacing = checked; text: qsTranslate("OnboardingPage", "Change tunnel and revoke previous permissions and Dot bindings") }
        MarvinButton {
            text: qsTranslate("OnboardingPage", "Connect"); variant: "primary"
            enabled: !panel.action && /^tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}$/.test(number.text.trim()) && (!wizard.changing || wizard.replacing) && (!!key.text || number.text.trim() === wizard.saved.tunnel_id)
            onClicked: panel.connectTunnel({tunnel_id: number.text.trim(), client_path: wizard.saved.tunnel_id ? wizard.saved.client_path : "@marvin",
                connect_at_start: true, route: {mode: wizard.routeMode, host: host.text, port: port.text}}, key.text.trim(), wizard.saved.tunnel_id || "")
        }
        Txt { Layout.fillWidth: true; visible: !!number.text && !/^tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}$/.test(number.text.trim()); color: Theme.amber; text: qsTranslate("OnboardingPage", "Copy the complete ID from the tunnel page.") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "connecting"
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "Connection"); value: wizard.check.state === "checking" ? (shell.tunnel.stage || qsTranslate("OnboardingPage", "Testing connection…")) : shell.connectionLabel }
        Notice { Layout.fillWidth: true; visible: !!message; warning: true; message: wizard.check.message || shell.tunnel.error || "" }
        MarvinButton { visible: wizard.online && !["checking", "error"].includes(wizard.check.state); text: qsTranslate("OnboardingPage", "Add plugin"); variant: "primary"; enabled: !panel.action; onClicked: wizard.visit("plugin") }
        MarvinButton { visible: wizard.check.state === "error" || (wizard.check.state !== "checking" && !wizard.online); text: qsTranslate("OnboardingPage", "Check settings"); onClicked: wizard.visit("key") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "plugin"
        SetupGuide { Layout.fillWidth: true; site: "chatgpt.com/plugins"; location: "Plugins  →  +  →  Add custom MCP server"; rows: [["Name", "Marvin"], ["Connection", qsTranslate("OnboardingPage", "Tunnel  ·  your tunnel")], ["Authentication", "No authentication"]]; controls: ["Create as a plugin"] }
        Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Enter Marvin, select Tunnel and your ID. Choose No authentication. Read the warning, select I understand and want to continue and click Create as a plugin.") }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: qsTranslate("OnboardingPage", "Open plugins"); variant: "primary"; onClicked: wizard.openSite("https://chatgpt.com/plugins") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Copy name"); onClicked: panel.copy("Marvin") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Copy ID"); enabled: !!wizard.saved.tunnel_id; onClicked: panel.copy(wizard.saved.tunnel_id) }
        }
        Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "Open tools on the plugin card, find marvin_get_status (Marvin status) and select Install. If already installed, proceed to testing.") }
        Disclosure {
            Layout.fillWidth: true; title: qsTranslate("OnboardingPage", "My screen looks different")
            Txt { Layout.fillWidth: true; text: qsTranslate("OnboardingPage", "If the tunnel is missing, verify ChatGPT workspace access on the tunnel page. For outdated tools, open plugin management and select Refresh.") }
            MarvinButton { text: qsTranslate("OnboardingPage", "OpenAI guide"); onClicked: wizard.openSite("https://developers.openai.com/api/docs/guides/custom-mcp-server") }
        }
        MarvinButton { objectName: "setupPluginInstalled"; text: qsTranslate("OnboardingPage", "Plugin installed"); enabled: !panel.action; onClicked: wizard.visit("test") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "test"
        SetupGuide { Layout.fillWidth: true; site: "chatgpt.com"; location: qsTranslate("OnboardingPage", "New chat"); controls: ["@Marvin", qsTranslate("OnboardingPage", "Send request")] }
        Txt { Layout.fillWidth: true; text: wizard.readAllowed ? qsTranslate("OnboardingPage", "Status reading allowed. Type @ in a new chat and choose your Marvin. Paste and send the test request.") : qsTranslate("OnboardingPage", "To test, allow ChatGPT to read Core status and the module list for this session.") }
        MarvinButton { visible: !wizard.readAllowed; text: qsTranslate("OnboardingPage", "Allow reading for session"); onClicked: panel.grantPolicy("read", "session") }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: qsTranslate("OnboardingPage", "Copy request"); enabled: wizard.readAllowed; onClicked: panel.copy(wizard.prompt) }
            MarvinButton { text: qsTranslate("OnboardingPage", "Open chat"); onClicked: wizard.openSite("https://chatgpt.com/") }
        }
        Txt { Layout.fillWidth: true; color: Theme.blue; text: shell.tunnel.setup_check === "succeeded" ? qsTranslate("OnboardingPage", "Status sent. Check the chat response.") : shell.tunnel.setup_check === "permission_denied" ? qsTranslate("OnboardingPage", "Request received. Allow reading and send again.") : qsTranslate("OnboardingPage", "Waiting for your chat request…") }
        Txt {
            Layout.fillWidth: true; visible: shell.tunnel.setup_check === "succeeded"
            text: qsTranslate("OnboardingPage", "Running now: ") + shell.modules.filter(m => m.state === "running").map(m => m.title || m.name).join(", ")
        }
        MarvinButton { visible: !shell.tunnel.setup_armed; text: qsTranslate("OnboardingPage", "Start test"); onClicked: wizard.visit("test") }
        MarvinButton { text: qsTranslate("OnboardingPage", "I see the chat response"); variant: "primary"; enabled: shell.tunnel.setup_check === "succeeded" && !panel.action; onClicked: panel.setupStep("ready", "confirm") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "ready"
        Pair { Layout.fillWidth: true; label: qsTranslate("OnboardingPage", "Local features"); value: wizard.checkedLocally ? qsTranslate("OnboardingPage", "Ready", "alternative 1") : qsTranslate("OnboardingPage", "Checking…") }
        Pair { Layout.fillWidth: true; label: "ChatGPT"; value: wizard.completion === "connected" ? qsTranslate("OnboardingPage", "Request confirmed") : qsTranslate("OnboardingPage", "Setup deferred") }
        Pair {
            Layout.fillWidth: true; visible: !!panel.state.onboarding?.last_chat_check
            label: qsTranslate("OnboardingPage", "Last chat test")
            value: panel.state.onboarding?.last_chat_check ? new Date(panel.state.onboarding.last_chat_check).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU")) : ""
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: qsTranslate("OnboardingPage", "Configure modules, Codex projects and permissions now or later.")
        }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { objectName: "finishSetup"; text: qsTranslate("OnboardingPage", "Open Marvin"); variant: "primary"; onClicked: shell.go("overview") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Modules"); onClicked: shell.go("modules") }
            MarvinButton { text: "Codex"; onClicked: shell.go("modules", "codex") }
            MarvinButton { text: qsTranslate("OnboardingPage", "Permissions"); onClicked: shell.go("settings", "", 1) }
        }
    }
    Flow {
        Layout.fillWidth: true; spacing: 10; visible: wizard.step !== "ready"; enabled: !panel.action
        MarvinButton { objectName: "setupBack"; visible: wizard.step !== "welcome" && wizard.check.state !== "checking"; text: qsTranslate("OnboardingPage", "Back"); onClicked: wizard.visit(wizard.steps[wizard.steps.indexOf(wizard.step)-1]) }
        MarvinButton { objectName: "pauseSetup"; text: qsTranslate("OnboardingPage", "Continue later"); variant: "link"; onClicked: { key.clear(); wizard.leaving = true; panel.setupStep(wizard.step, "pause") } }
    }
}
