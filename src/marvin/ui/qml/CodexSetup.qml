import QtQuick
import QtQuick.Layouts

Card {
    id: box
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property var setup: snapshot.setup || ({})
    readonly property bool active: ["signing_in", "downloading", "unpacking", "reading"].includes(setup.state)
    readonly property bool maySend: panel.grants.some(g => g.name === "codex" && g.enabled)
    readonly property bool fileAccess: panel.grants.some(g => g.name === "system_file_read" && g.enabled)
    readonly property bool hasDotRules: panel.grants.some(g => g.name === "dot_delegate")
    readonly property bool repeatable: !!setup.test_task && controller.focusId === setup.test_task &&
        ["failed", "succeeded", "interrupted", "expired", "cancelled", "needs_review"].includes(controller.resultState)
    readonly property bool needsInstall: ["codex_missing", "codex_version", "codex_installation"].includes(snapshot.reason)
    readonly property string progressLabel: {
        if (setup.state === "downloading") return qsTranslate("CodexSetup", "Downloading Codex") + (setup.total ? " · " + Math.floor(100 * setup.bytes / setup.total) + "%" : "…");
        if (setup.state === "unpacking") return qsTranslate("CodexSetup", "Checking and installing components…");
        if (setup.state === "signing_in") return qsTranslate("CodexSetup", "Waiting for browser sign-in…");
        if (setup.state === "reading") return qsTranslate("CodexSetup", "Waiting for permission to view the file…");
        if (setup.state === "error") return setup.message || qsTranslate("CodexSetup", "Could not complete setup.");
        return "";
    }
    property bool openRequested: false
    onSetupChanged: {
        if (openRequested && setup.login_pending && !panel.action) {
            openRequested = false;
            act("open_login");
        }
    }
    Component.onDestruction: if (setup.state === "signing_in") panel.setupCodex("cancel", "")
    function act(action, value) { panel.setupCodex(action, value || "") }
    Connections {
        target: panel
        function onCodexSetupTask(id) { box.controller.openTask(id); box.controller.load() }
    }
    Txt { Layout.fillWidth: true; text: qsTranslate("CodexSetup", "Connect Codex"); strong: true; size: 20 }
    Txt { Layout.fillWidth: true; color: Theme.muted; text: !controller.enabledModule ? qsTranslate("CodexSetup", "Enable the module to find Codex on this PC.") :
        box.needsInstall ? qsTranslate("CodexSetup", "Marvin needs a compatible client version.") :
        box.snapshot.auth === "chatgpt" ? qsTranslate("CodexSetup", "ChatGPT sign-in confirmed.") :
        box.snapshot.reason === "codex_login" ? qsTranslate("CodexSetup", "Sign in to your account in the browser.") : box.controller.connection.label || qsTranslate("CodexSetup", "Checking client…") }
    Flow {
        Layout.fillWidth: true; spacing: 8; enabled: !panel.action
        MarvinButton { text: qsTranslate("CodexSetup", "Enable Codex"); visible: !controller.enabledModule; onClicked: panel.module("codex", true) }
        MarvinButton { text: qsTranslate("CodexSetup", "Install for Marvin"); visible: controller.enabledModule && box.needsInstall && !box.active; onClicked: box.act("install") }
        MarvinButton { text: qsTranslate("CodexSetup", "Sign in with ChatGPT"); visible: controller.enabledModule && box.snapshot.reason === "codex_login" && !box.active; onClicked: { box.openRequested = true; box.act("login") } }
        MarvinButton { text: qsTranslate("CodexSetup", "Open sign-in page"); visible: !!box.setup.login_pending; onClicked: box.act("open_login") }
        MarvinButton { text: qsTranslate("CodexSetup", "Cancel"); visible: box.active; onClicked: box.act("cancel") }
    }
    Notice { Layout.fillWidth: true; visible: !!box.progressLabel; message: box.progressLabel; warning: box.setup.state === "error" }
    Disclosure {
        Layout.fillWidth: true; visible: controller.enabledModule; title: qsTranslate("CodexSetup", "Test task")
        Txt { Layout.fillWidth: true; text: qsTranslate("CodexSetup", "Codex will only receive the question “How many letters are in the word Marvin?” This uses your account quota.") }
        MarvinButton { visible: !box.maySend; text: qsTranslate("CodexSetup", "Allow tasks for this session"); onClicked: panel.grantPolicy("codex", "session") }
        MarvinButton { text: box.setup.test_sent ? qsTranslate("CodexSetup", "Show test task") : qsTranslate("CodexSetup", "Send test"); enabled: !panel.action && (!!box.setup.test_task || (box.maySend && !!box.snapshot.ready && !box.active)); onClicked: box.setup.test_task ? box.controller.openTask(box.setup.test_task) : box.act("test") }
        MarvinButton { visible: box.repeatable; text: qsTranslate("CodexSetup", "Send new test"); enabled: box.maySend && !!box.snapshot.ready && !panel.action && !box.active; onClicked: box.act("repeat_test", box.setup.test_task) }
    }
    Disclosure {
        Layout.fillWidth: true; visible: controller.enabledModule; title: qsTranslate("CodexSetup", "Projects and working folders")
        Txt { Layout.fillWidth: true; text: qsTranslate("CodexSetup", "Choose a project folder. Sharing a snippet requires separate consent.") }
        Choice {
            Layout.fillWidth: true; visible: count > 0; model: box.setup.projects || []
            currentIndex: (box.setup.projects || []).indexOf(box.setup.project)
            onActivated: i => box.act("select", model[i])
        }
        Flow {
            Layout.fillWidth: true; spacing: 8; enabled: !panel.action && !box.active
            MarvinButton { text: qsTranslate("CodexSetup", "Add folder"); onClicked: box.act("browse") }
            MarvinButton { text: qsTranslate("CodexSetup", "Remove from list"); visible: !!box.setup.project; onClicked: box.act("remove", box.setup.project) }
            MarvinButton { text: qsTranslate("CodexSetup", "Select text file"); visible: !!box.setup.project && box.fileAccess; onClicked: box.act("file", box.setup.project) }
        }
        Txt { Layout.fillWidth: true; visible: !!box.setup.project && !box.fileAccess; color: Theme.muted; text: qsTranslate("CodexSetup", "Snippets require System permission to read files in the selected location.") }
        Txt { Layout.fillWidth: true; visible: !!box.setup.preview; text: qsTranslate("CodexSetup", "Text to send to OpenAI Codex"); strong: true }
        Txt { Layout.fillWidth: true; visible: !!box.setup.preview; text: box.setup.preview || "" }
        Flow {
            visible: !!box.setup.preview; Layout.fillWidth: true; spacing: 8
            MarvinButton { text: qsTranslate("CodexSetup", "Send this text"); enabled: box.maySend && !panel.action && !!box.snapshot.ready; onClicked: box.act("send", box.setup.preview_id) }
            MarvinButton { text: qsTranslate("CodexSetup", "Decline"); onClicked: box.act("discard") }
        }
    }
    Disclosure {
        Layout.fillWidth: true; title: qsTranslate("CodexSetup", "Tasks from Dot")
        Txt { Layout.fillWidth: true; text: box.hasDotRules ? qsTranslate("CodexSetup", "Choose allowed events, a recipient and limits in Dot settings.") : qsTranslate("CodexSetup", "Event-based delegation is unavailable in this version.") }
        MarvinButton { visible: box.hasDotRules; text: qsTranslate("CodexSetup", "Open Dot rules"); onClicked: { shell.dotTab = 4; shell.initiativeSection = 2; shell.go("modules", "dot"); } }
    }
}
