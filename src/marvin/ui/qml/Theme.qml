pragma Singleton
import QtQuick

QtObject {
    readonly property string profile: panel.preferences.assistant || "marvin"
    readonly property bool warm: profile === "covas"
    readonly property color bg: warm ? "#15120f" : "#0c121a"
    readonly property color surface: warm ? "#201c18" : "#151e29"
    readonly property color raised: warm ? "#332b22" : "#222e3e"
    readonly property color border: warm ? "#443a30" : "#304154"
    readonly property color text: "#e9ecf2"
    readonly property color muted: "#b4bfce"
    readonly property color blue: warm ? "#ffb55e" : "#a6d4ff"
    readonly property color selected: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .12))
    readonly property color hover: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .18))
    readonly property color pressed: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .25))
    readonly property color highlight: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .42))
    readonly property color green: "#8dceb1"
    readonly property color amber: "#dfbb83"
    readonly property color danger: "#eea0ab"
    readonly property string family: Qt.platform.os === "windows" ? "Segoe UI" : "Liberation Sans"
    readonly property int micro: 130
    readonly property int transition: 200
    readonly property int easing: Easing.OutCubic
    function motion(item, major) {
        return panel.preferences.animations && item.visible && item.Window.window?.visible && item.Window.window.visibility !== Window.Minimized ? (major ? transition : micro) : 0;
    }
    function observationTime(value) {
        if (!value) return "—";
        const d = new Date(value);
        return d.toDateString() === new Date().toDateString()
            ? d.toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"), "HH:mm:ss")
            : d.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), Qt.uiLanguage.startsWith("en") ? "yyyy-MM-dd HH:mm:ss" : "dd.MM.yy HH:mm:ss");
    }
    function outcome(s) {
        return ({received:qsTranslate("Theme", "Received"), succeeded:qsTranslate("Theme", "Completed"), failed:qsTranslate("Theme", "Tool error"),permission_denied:qsTranslate("Theme", "Access blocked")})[s] || (s ? error(s) : "—");
    }
    function metric(n) {
        return n === null || n === undefined ? "—" : Math.round(n).toString();
    }
    function diskInk(used) { return used>=95 ? danger : used>=85 ? amber : blue }
    function diskWarning(used) { return used>=95 ? qsTranslate("Theme", "Critically low space") : used>=85 ? qsTranslate("Theme", "Low free space") : "" }
    function diskSize(bytes) {
        if (bytes == null) return "—";
        const size = Math.round(bytes / 1073741824 * 10) / 10;
        return size.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",Number.isInteger(size) ? 0 : 1) + qsTranslate("Theme", " GB");
    }
    function gb(n) {
        return n === null || n === undefined ? "—" : (n / 1073741824).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1);
    }
    function stamp(s) {
        return s ? new Date(s).toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"), "HH:mm:ss") : "—";
    }
    readonly property var moduleStyles: ({
        system: {ink: "#8ccaff", instrument: "hardware"},
        edgpt: {ink: "#efb369", instrument: "navigation"},
        codex: {ink: warm ? blue : "#80d5c5", instrument: "codex"},
        desktop: {ink: "#c2a9ff", instrument: "display"}
    })
    function moduleStyle(name) {
        return moduleStyles[name] || {ink: blue, instrument: ""};
    }
    function channel(s) {
        return ({
                    unconfigured: qsTranslate("Theme", "Connection not configured"),
                    retrying: qsTranslate("Theme", "Reconnecting"),
                    connected: qsTranslate("Theme", "Transport ready"),
                    recent_activity: qsTranslate("Theme", "Request confirmed"),
                    disconnected: qsTranslate("Theme", "Tunnel disconnected"),
                    degraded: qsTranslate("Theme", "Channel error"),
                    connecting: qsTranslate("Theme", "Connecting…")
                })[s] || qsTranslate("Theme", "No information");
    }
    function status(s) {
        return ({
                    running: qsTranslate("Theme", "Running"),
                    queued: qsTranslate("Theme", "Queued"),
                    approved: qsTranslate("Theme", "Confirmed"),
                    delivered: qsTranslate("Theme", "Delivered"), answered: qsTranslate("Theme", "Response received"), preparing: qsTranslate("Theme", "Preparing"),
                    rate_limited: qsTranslate("Theme", "Delivery limit"), revoked: qsTranslate("Theme", "Access revoked"), superseded: qsTranslate("Theme", "State changed"),
                    awaiting_approval: qsTranslate("Theme", "Pending decision"),
                    waiting_registration: qsTranslate("Theme", "Waiting for recipient registration"),
                    waiting_permission: qsTranslate("Theme", "Event permission required"),
                    succeeded: qsTranslate("Theme", "Complete"),
                    failed: qsTranslate("Theme", "Error"),
                    cancelled: qsTranslate("Theme", "Cancelled"),
                    expired: qsTranslate("Theme", "Expired"),
                    needs_review: qsTranslate("Theme", "Needs review"),
                    partially_succeeded: qsTranslate("Theme", "Partially complete"),
                    interrupted: qsTranslate("Theme", "Interrupted"),
                    displayed: qsTranslate("Theme", "Showing"),
                    dismissed: qsTranslate("Theme", "Closed"),
                    stored: qsTranslate("Theme", "Saved in history"),
                    applied: qsTranslate("Theme", "Checked"),
                    pending: qsTranslate("Theme", "Waiting"),
                    not_applied: qsTranslate("Theme", "Unchanged"),
                    intent: qsTranslate("Theme", "Checking"),
                    observed_before: qsTranslate("Theme", "Original value"),
                    observed_after: qsTranslate("Theme", "New value"),
                    observed_other: qsTranslate("Theme", "Target changed"),
                    ready: qsTranslate("Theme", "Ready"),
                    connected: qsTranslate("Theme", "Connected"),
                    unknown: qsTranslate("Theme", "Unknown"),
                    stopped: qsTranslate("Theme", "Stopped"),
                    not_ready: qsTranslate("Theme", "Not ready"),
                    unreachable: qsTranslate("Theme", "Unavailable"),
                    reachable: qsTranslate("Theme", "Available"),
                    healthy: qsTranslate("Theme", "Available"),
                    direct: qsTranslate("Theme", "Direct")
                })[s] || s || "—";
    }
    function job(s, category) {
        if (s === "system_diagnostics") {
            return ({hardware:qsTranslate("Theme", "Hardware diagnostics"),resources:qsTranslate("Theme", "System load analysis"),gpu:qsTranslate("Theme", "GPU diagnostics"),
                     storage:qsTranslate("Theme", "Drive analysis"),temperatures:qsTranslate("Theme", "Temperature check"),processes:qsTranslate("Theme", "Process analysis"),
                     applications:qsTranslate("Theme", "App check"),services:qsTranslate("Theme", "Service check"),scheduler:qsTranslate("Theme", "Scheduler check"),
                     adapters:qsTranslate("Theme", "Network adapter check"),connections:qsTranslate("Theme", "Connection check"),
                     reachability:qsTranslate("Theme", "Network availability check"),events:qsTranslate("Theme", "Windows log analysis")})[category] || qsTranslate("Theme", "Windows diagnostics")
        }
        return ({
                    codex: qsTranslate("Theme", "Codex analysis"),
                    backup: qsTranslate("Theme", "Backup"),
                    system_file_analysis: qsTranslate("Theme", "File analysis"),
                    system_disk_scan: qsTranslate("Theme", "Previous file analysis"),
                    edgpt_import: qsTranslate("Theme", "Elite Dangerous Journal import"),
                    verify_storage: qsTranslate("Theme", "Storage verification"),
                    operation: qsTranslate("Theme", "System operation")
                })[s] || qsTranslate("Theme", "Background task");
    }
    function error(s) {
        return ({
                    permission_denied: qsTranslate("Theme", "Access revoked or request denied."),
                    analysis_shutdown: qsTranslate("Theme", "Windows did not confirm analysis worker shutdown."),
                    uac_cancelled: qsTranslate("Theme", "Elevation cancelled. End the session to resume standard analysis."),
                    snapshot_expired: qsTranslate("Theme", "Session results released. Analyse again."),
                    snapshot_revision_changed: qsTranslate("Theme", "Results changed. Open first page."),
                    snapshot_visibility_unavailable: qsTranslate("Theme", "Could not verify access. Analyse again."),
                    analysis_incomplete: qsTranslate("Theme", "Wait for analysis to finish."),
                    analysis_busy: qsTranslate("Theme", "Analysis still running."),
                    resource_limit: qsTranslate("Theme", "Insufficient resources for analysis."),
                    local_action_required: qsTranslate("Theme", "Check the app or installer window. Local action may be required."),
                    verification_timeout: qsTranslate("Theme", "Verification timed out. Check the result in Windows before retrying."),
                    restart_required: qsTranslate("Theme", "Windows Installer requested a restart. Check the application locally."),
                    unsupported: qsTranslate("Theme", "Provider unavailable for this target."),
                    source_unavailable: qsTranslate("Theme", "Could not retrieve source data."),
                    expired_plan: qsTranslate("Theme", "Consent expired. A new plan is required."),
                    stale_target: qsTranslate("Theme", "Target changed after plan preparation."),
                    helper_unavailable: qsTranslate("Theme", "Native worker unavailable."),
                    needs_review: qsTranslate("Theme", "Verify current state before the next change."),
                    conflict: qsTranslate("Theme", "Plan contents changed."),
                    cancelled: qsTranslate("Theme", "Execution stopped."),
                    FileNotFoundError: qsTranslate("Theme", "Data source missing."),
                    PermissionError: qsTranslate("Theme", "Insufficient permissions for this operation.")
                })[s] || s || "";
    }
    function stateInk(s) {
        if (["failed","error","challenge_failed","delivery_error","external_error"].includes(s)) return danger
        if (["awaiting_approval","needs_review","awaiting_consent","interrupted"].includes(s)) return amber
        if (["new","open","running","analyzing","fixing","sending"].includes(s)) return blue
        if (["registered","succeeded","answered","delivered","saved","pr_created"].includes(s)) return green
        return muted
    }
    function tone(s) {
        return ["succeeded", "displayed", "running", "applied"].includes(s) ? green : ["failed", "needs_review"].includes(
                                                                                  s) ? danger : amber;
    }
}
