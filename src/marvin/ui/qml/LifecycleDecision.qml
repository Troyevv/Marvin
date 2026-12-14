import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: decision
    required property var operation
    readonly property var step: operation.plan?.steps?.[0] || ({})
    readonly property bool review: operation.kind === "plan"
    spacing: 12
    SectionTitle {
        Layout.fillWidth: true; glyph: "shield-check"
        title: ({launch:qsTranslate("LifecycleDecision", "Launch application"),close:qsTranslate("LifecycleDecision", "Close normally"),terminate:qsTranslate("LifecycleDecision", "Force quit"),uninstall:qsTranslate("LifecycleDecision", "Uninstall application")})[decision.step.method] || ""
    }
    Fact { Layout.fillWidth: true; label: decision.step.source || ""; value: [decision.step.name, decision.step.version].filter(Boolean).join(" · "); glyph: "crosshair" }
    Txt { Layout.fillWidth: true; visible: !!text; text: decision.step.executable || decision.step.publisher || ""; wrapMode: Text.WrapAnywhere }
    Txt { Layout.fillWidth: true; visible: !!decision.step.pid; text: "PID " + (decision.step.pid || "") + qsTranslate("LifecycleDecision", " · launch ") + (decision.step.created_ticks ? new Date(Number(decision.step.created_ticks)/10000 - 11644473600000).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "dd.MM.yyyy HH:mm:ss") : "") }
    Notice {
        Layout.fillWidth: true
        visible: decision.review
        warning: ["terminate","uninstall"].includes(decision.step.method)
        message: ({launch:qsTranslate("LifecycleDecision", "The application will open without arguments in the current session."),
            close:qsTranslate("LifecycleDecision", "Windows will request a normal close. The app may offer to save your document."),
            terminate:qsTranslate("LifecycleDecision", "Unsaved data will be lost. Process memory cannot be restored."),
            uninstall:qsTranslate("LifecycleDecision", "Windows Installer will remove the application for this user. Reinstallation requires a separate installer. Automatic restart is disabled.")})[decision.step.method] || ""
    }
    Fact { visible: !decision.review; Layout.fillWidth: true; label: qsTranslate("LifecycleDecision", "Result"); value: Theme.status(decision.operation.state); glyph: "list-checks" }
    Txt { visible: !!decision.operation.error; Layout.fillWidth: true; text: Theme.error(decision.operation.error); color: Theme.amber }
    Disclosure {
        Layout.fillWidth: true; title: qsTranslate("LifecycleDecision", "Identity and confirmation")
        Pair { Layout.fillWidth: true; label: qsTranslate("LifecycleDecision", "Target"); value: decision.step.identity || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("LifecycleDecision", "Plan SHA-256"); value: decision.operation.digest || "—" }
        Pair { Layout.fillWidth: true; label: qsTranslate("LifecycleDecision", "Valid until"); value: Theme.observationTime(new Date((decision.operation.plan?.expires || 0)*1000)) }
    }
}
