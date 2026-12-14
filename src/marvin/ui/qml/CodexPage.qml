import QtQuick
import QtQuick.Layouts

GridLayout {
    id: page
    objectName: "codexPage"
    columns: width >= 980 ? 2 : 1
    columnSpacing: 20; rowSpacing: 16
    property var connection: ({})
    property bool requesting: false
    property var snapshot: ({})
    property var selected: ({})
    property int before: 0
    property int modelOffset: 0
    property string taskId: ""
    property var catalog: []
    readonly property var names: [qsTranslate("CodexPage", "Automatic")].concat(catalog.map(m => m.id))
    readonly property string chosenModel: snapshot.selection?.model || ""
    readonly property var chosen: catalog.find(m => chosenModel ? m.id === chosenModel : m.default) || ({})
    readonly property var efforts: ["", ...(chosen.efforts || [])]
    readonly property var levels: efforts.map(e => ({"":qsTranslate("CodexPage", "Default"), none:qsTranslate("CodexPage", "None"), minimal:qsTranslate("CodexPage", "Minimal"),
        low:qsTranslate("CodexPage", "Low"), medium:qsTranslate("CodexPage", "Medium"), high:qsTranslate("CodexPage", "High"), xhigh:qsTranslate("CodexPage", "Extra high")})[e] || e)
    readonly property var limitGroups: Object.entries(snapshot.limit_buckets || {}).filter(pair => pair[1] && Object.keys(pair[1]).length)
    readonly property bool enabledModule: shell.modules.some(m => m.name === "codex" && m.state === "running")
    property var tasks: []
    readonly property var sessions: {
        const grouped = new Map()
        for (const task of tasks) {
            if (!grouped.has(task.session_id)) grouped.set(task.session_id, [])
            grouped.get(task.session_id).push(task)
        }
        return Array.from(grouped, ([session, rows]) => ({session, rows}))
    }
    readonly property var latest: tasks[0] || ({})
    readonly property string focusId: taskId || snapshot.active || latest.id || ""
    readonly property var row: tasks.find(t => t.id === focusId) || ({})
    readonly property var detail: selected.task_id === focusId ? selected : ({})
    readonly property string resultState: detail.state || row.state || ""
    readonly property bool streaming: !!focusId && focusId === snapshot.active
    readonly property bool problem: ["failed", "interrupted", "needs_review", "expired"].includes(resultState)
    readonly property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    function tone(state) {
        if (state === "succeeded") return Theme.green
        if (state === "failed") return Theme.danger
        if (["interrupted", "needs_review", "expired"].includes(state)) return Theme.amber
        return state === "running" ? ink : Theme.muted
    }
    function icon(state) {
        return ({succeeded:"check-circle", failed:"warning", interrupted:"link-break", cancelled:"stop-circle",
                 running:"pulse", queued:"clock", expired:"timer"})[state] || "file-text"
    }
    function load() {
        panel.codexPage(before, modelOffset)
        if (focusId && (streaming || detail.state !== row.state || !detail.task_id)) panel.codexTask(focusId)
    }
    function openTask(id) {
        taskId = id
    }
    function routeLabel(route) {
        if (!route || route.mode === "direct") return qsTranslate("CodexPage", "Direct")
        return route.mode.toUpperCase() + " · " + (route.host.includes(":") ? "[" + route.host + "]" : route.host) + ":" + route.port
    }
    onEnabledModuleChanged: Qt.callLater(load)
    Component.onCompleted: load()
    onFocusIdChanged: if (focusId) panel.codexTask(focusId)
    Timer {
        interval: page.connection.checking || page.requesting ? 100 : page.snapshot.active ? 450 : 1000
        running: page.visible && shell.visible
        repeat: true
        onTriggered: page.load()
    }
    Connections {
        target: panel
        function onCodexCheckReady(value) { page.requesting = false; if (value.stage) page.connection = value; page.load() }
        function onCodexPageReady(value) {
            if ((value.before || 0) !== page.before || (value.model_offset || 0) !== page.modelOffset) return
            if ((value.connection?.attempt || 0) < (page.connection.attempt || 0)) return
            const rows = value.tasks || []
            if (JSON.stringify(page.tasks) !== JSON.stringify(rows)) page.tasks = rows
            const models = value.models || []
            if (JSON.stringify(page.catalog) !== JSON.stringify(models)) page.catalog = models
            page.connection = value.connection || ({})
            page.snapshot = value
        }
        function onCodexTaskReady(value) { if (value.task_id === page.focusId) page.selected = value }
    }

    ColumnLayout {
        Layout.fillWidth: true; Layout.preferredWidth: page.columns === 2 ? 760 : 1
        Layout.alignment: Qt.AlignTop; spacing: 16
        CodexHero {
            objectName: "codexHero"
            Layout.fillWidth: true; snapshot: page.snapshot; connection: page.connection; moduleOn: page.enabledModule
            lastState: page.before === 0 ? page.latest.state || "" : ""
        }
        CodexSetup { Layout.fillWidth: true; controller: page }
        Card {
            id: response
            Layout.fillWidth: true; spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 10
                Glyph { symbol: "codex-branch"; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                Txt {
                    Layout.fillWidth: true; strong: true; size: 20
                    text: !page.focusId ? qsTranslate("CodexPage", "Codex response") : page.streaming ? qsTranslate("CodexPage", "Direct response") : page.problem ? qsTranslate("CodexPage", "Task diagnostics") : qsTranslate("CodexPage", "Task response")
                }
                MarvinButton {
                    objectName: "codexCancel"
                    visible: page.streaming; text: qsTranslate("CodexPage", "Cancel"); variant: "danger"; glyph: "stop-circle"
                    onClicked: panel.cancelJob(page.focusId)
                }
                MarvinButton {
                    visible: !!page.snapshot.active && !page.streaming; text: qsTranslate("CodexPage", "Active task"); variant: "link"; onClicked: page.openTask(page.snapshot.active)
                }
            }
            Rectangle {
                id: output
                Layout.fillWidth: true
                implicitHeight: outputBody.implicitHeight + 32
                radius: 7; color: Theme.bg
                Rectangle {
                    anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
                    anchors.margins: 1; width: 3; radius: 1.5
                    color: page.focusId ? page.tone(page.resultState) : Theme.border
                    Behavior on color { ColorAnimation { duration: Theme.motion(output) } }
                }
                ColumnLayout {
                    id: outputBody
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 17 }
                    spacing: 7
                    StatusLabel {
                        Layout.fillWidth: true; glyph: page.focusId ? "pulse" : "chat-text"
                        ink: page.focusId ? page.tone(page.resultState) : Theme.muted
                        label: page.focusId ? Theme.status(page.resultState) : qsTranslate("CodexPage", "No responses yet")
                    }
                    Pair {
                        visible: page.streaming && !!page.snapshot.partial
                        Layout.fillWidth: true; label: qsTranslate("CodexPage", "Characters received"); value: String(page.snapshot.partial?.length ?? "—")
                    }
                    Txt {
                        objectName: "codexOutput"
                        Layout.fillWidth: true; size: 16
                        text: !page.focusId ? qsTranslate("CodexPage", "The response will appear here when ChatGPT submits a task.") :
                            page.streaming ? page.snapshot.partial || page.detail.partial || qsTranslate("CodexPage", "Waiting for the first part of the response…") :
                            page.detail.result?.text || page.detail.diagnostic || Theme.error(page.row.error) || (page.resultState === "cancelled" ? qsTranslate("CodexPage", "Execution stopped.") : qsTranslate("CodexPage", "Getting result…"))
                    }
                    Txt {
                        visible: page.resultState === "interrupted"; Layout.fillWidth: true; color: Theme.amber; size: 14
                        text: qsTranslate("CodexPage", "Codex outcome unknown. Marvin did not retry the task.")
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; visible: !!page.focusId
                Txt {
                    Layout.fillWidth: true; color: Theme.muted; size: 13
                    text: [page.detail.input_mode === "image" ? qsTranslate("CodexPage", "Image") : page.detail.input_mode === "text" ? qsTranslate("CodexPage", "Text") : "",
                           page.detail.model || "", page.row.updated ? Theme.observationTime(page.row.updated) : ""].filter(Boolean).join("   ·   ")
                }
            }
            Disclosure {
                objectName: "codexTaskDetails"
                Layout.fillWidth: true; visible: !!page.focusId; title: qsTranslate("CodexPage", "Task data")
                Pair { Layout.fillWidth: true; label: qsTranslate("CodexPage", "Task"); value: page.focusId }
                Pair { Layout.fillWidth: true; label: qsTranslate("CodexPage", "Session"); value: page.row.session_id || qsTranslate("CodexPage", "No information") }
                Pair { Layout.fillWidth: true; visible: !!page.detail.error; label: qsTranslate("CodexPage", "Diagnostic code"); value: page.detail.error || "" }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 6
            RowLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: qsTranslate("CodexPage", "Tasks and sessions"); size: 20; strong: true }
                Glyph { symbol: "clock-counter-clockwise"; color: Theme.muted; Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
            }
            Txt {
                visible: !page.tasks.length; Layout.fillWidth: true; color: Theme.muted
                text: qsTranslate("CodexPage", "No Codex tasks in this profile yet.")
            }
            Repeater {
                model: page.sessions
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        Layout.fillWidth: true; Layout.topMargin: 5; spacing: 7
                        Glyph { symbol: "codex-branch"; color: page.ink; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
                        Txt { text: qsTranslate("CodexPage", "Session ") + modelData.session.slice(0, 8); size: 13; color: Theme.muted }
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                    }
                    Repeater {
                        model: modelData.rows
                        MarvinButton {
                            required property var modelData
                            readonly property bool picked: page.focusId === modelData.id
                            Layout.fillWidth: true; implicitHeight: Math.max(50, contentItem.implicitHeight + 14)
                            objectName: "codexTask-" + modelData.id
                            Accessible.name: qsTranslate("CodexPage", "Open task ") + Theme.status(modelData.state) + qsTranslate("CodexPage", ", session ") + modelData.session_id.slice(0,8)
                            selected: picked; variant: "ghost"
                            onClicked: page.openTask(modelData.id)
                            contentItem: RowLayout {
                                spacing: 12
                                Glyph { symbol: page.icon(modelData.state); color: page.tone(modelData.state); Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 2
                                    Txt { Layout.fillWidth: true; text: Theme.status(modelData.state); strong: true; size: 15 }
                                    Txt { Layout.fillWidth: true; text: qsTranslate("CodexPage", "Request ") + modelData.id.slice(0,8); color: Theme.muted; size: 13 }
                                }
                                Txt { text: Theme.observationTime(modelData.updated); color: Theme.muted; size: 13 }
                                Glyph { symbol: "caret-right"; color: picked ? page.ink : Theme.muted; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
                            }
                            background: Rectangle {
                                radius: 7
                                color: parent.hovered ? Theme.hover : parent.picked ? Theme.selected : Theme.surface
                                border.color: parent.visualFocus ? Theme.blue : parent.picked ? page.ink : Theme.border
                            }
                        }
                    }
                }
            }
            RowLayout {
                visible: page.before > 0 || !!page.snapshot.next
                MarvinButton { visible: page.before > 0; text: qsTranslate("CodexPage", "Latest"); variant: "link"; onClicked: { page.taskId = ""; page.before = 0; page.load() } }
                MarvinButton { visible: !!page.snapshot.next; text: qsTranslate("CodexPage", "Previous tasks"); variant: "link"; onClicked: { page.taskId = ""; page.before = page.snapshot.next; page.load() } }
            }
        }
    }

    ColumnLayout {
        Layout.fillWidth: true; Layout.preferredWidth: page.columns === 2 ? 420 : 1
        Layout.alignment: Qt.AlignTop; spacing: 16
        Card {
            Layout.fillWidth: true
            GridLayout {
                Layout.fillWidth: true
                columns: width >= quotaTitle.implicitWidth + refreshButton.implicitWidth + 12 ? 2 : 1
                columnSpacing: 12; rowSpacing: 5
                Txt { id: quotaTitle; Layout.fillWidth: true; text: qsTranslate("CodexPage", "Subscription limits"); strong: true; size: 19 }
                MarvinButton {
                    id: refreshButton
                    Layout.alignment: Qt.AlignLeft
                    objectName: "codexRefresh"; text: page.requesting || page.connection.checking ? qsTranslate("CodexPage", "Checking…") : qsTranslate("CodexPage", "Check")
                    glyph: "arrows-clockwise"; spinning: !!page.connection.checking
                    enabled: page.enabledModule && !page.snapshot.active && !page.requesting && !page.connection.checking
                    onClicked: { page.requesting = true; panel.refreshCodex() }
                }
            }
            Txt { Layout.fillWidth: true; color: Theme.muted; size: 13; text: page.snapshot.observed_at ? qsTranslate("CodexPage", "Checked ") + Theme.observationTime(page.snapshot.observed_at) : qsTranslate("CodexPage", "Not checked yet") }
            Txt {
                Layout.fillWidth: true; visible: !!page.connection.last_connected_at; color: Theme.muted; size: 13
                text: qsTranslate("CodexPage", "Last connection ") + Theme.observationTime(page.connection.last_connected_at)
            }
            Pair {
                visible: !!page.snapshot.effective_route; Layout.fillWidth: true
                label: page.snapshot.route?.mode === "inherit" ? qsTranslate("CodexPage", "Marvin route") : qsTranslate("CodexPage", "Codex route")
                value: page.routeLabel(page.snapshot.effective_route); ink: page.ink
            }
            Repeater {
                model: Object.entries(page.snapshot.limits || {})
                CodexQuota {
                    required property var modelData
                    Layout.fillWidth: true
                    label: modelData[0] === "primary" ? qsTranslate("CodexPage", "Primary window") : qsTranslate("CodexPage", "Secondary window")
                    window: modelData[1]
                }
            }
            Txt { Layout.fillWidth: true; visible: !Object.keys(page.snapshot.limits || {}).length && !page.limitGroups.length; text: qsTranslate("CodexPage", "No limit data"); color: Theme.muted; size: 14 }
            Disclosure {
                Layout.fillWidth: true; title: qsTranslate("CodexPage", "Limits by category"); visible: page.limitGroups.length > 0
                Repeater {
                    model: page.limitGroups
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Txt { Layout.fillWidth: true; text: modelData[0]; strong: true }
                        Repeater {
                            model: Object.entries(modelData[1])
                            CodexQuota {
                                required property var modelData
                                Layout.fillWidth: true
                                label: modelData[0] === "primary" ? qsTranslate("CodexPage", "Primary window") : qsTranslate("CodexPage", "Secondary window")
                                window: modelData[1]
                            }
                        }
                    }
                }
            }
            Disclosure {
                id: routing; objectName: "codexRouteDetails"
                Layout.fillWidth: true; title: qsTranslate("CodexPage", "App Server route")
                property var modes: ["inherit","direct","http","socks5"]
                onExpandedChanged: if (expanded) {
                    const route = page.snapshot.route || ({mode:"inherit",host:"127.0.0.1",port:9090})
                    source.currentIndex = ["inherit","direct"].includes(route.mode) ? modes.indexOf(route.mode) : 2
                    protocol.currentIndex = route.mode === "socks5" ? 1 : 0
                    address.text = route.host; port.text = String(route.port)
                }
                Choice {
                    id: source; objectName: "codexRouteMode"; Layout.fillWidth: true
                    Accessible.name: qsTranslate("CodexPage", "Codex connection route")
                    model: [qsTranslate("CodexPage", "Marvin settings"), qsTranslate("CodexPage", "Direct"), qsTranslate("CodexPage", "Custom proxy")]
                }
                Choice {
                    id: protocol; Layout.fillWidth: true; visible: source.currentIndex === 2
                    Accessible.name: qsTranslate("CodexPage", "Proxy protocol"); model: ["HTTP", "SOCKS5"]
                }
                RowLayout {
                    visible: source.currentIndex === 2; Layout.fillWidth: true
                    Entry { id: address; Layout.fillWidth: true; placeholderText: qsTranslate("CodexPage", "Proxy address"); Accessible.name: placeholderText }
                    Entry {
                        id: port; Layout.preferredWidth: 80; placeholderText: qsTranslate("CodexPage", "Port"); Accessible.name: placeholderText
                        validator: IntValidator { bottom: 1; top: 65535 }
                    }
                }
                MarvinButton {
                    text: qsTranslate("CodexPage", "Apply route"); enabled: page.enabledModule && !page.snapshot.active && (source.currentIndex !== 2 || (address.text.trim().length > 0 && port.acceptableInput))
                    onClicked: panel.saveCodexRoute(source.currentIndex === 2 ? (protocol.currentIndex ? "socks5" : "http") : routing.modes[source.currentIndex], address.text.trim() || "127.0.0.1", Number(port.text) || 9090)
                }
            }
            Disclosure {
                Layout.fillWidth: true; title: qsTranslate("CodexPage", "Connection diagnostics")
                Pair { Layout.fillWidth: true; label: qsTranslate("CodexPage", "Status"); value: page.connection.label || qsTranslate("CodexPage", "No information") }
                Pair { Layout.fillWidth: true; visible: !!page.snapshot.installation; label: qsTranslate("CodexPage", "Installation"); value: ({"npm":"npm", "native":qsTranslate("CodexPage", "Native CLI"), "override":qsTranslate("CodexPage", "Specified path")})[page.snapshot.installation] || "" }
                Pair { Layout.fillWidth: true; visible: !!page.connection.check; label: qsTranslate("CodexPage", "Check", "alternative 1"); value: page.connection.check || "" }
                Repeater {
                    model: page.connection.trace || []
                    Pair { required property var modelData; Layout.fillWidth: true; label: modelData.label; value: Theme.observationTime(modelData.at) }
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Txt { text: qsTranslate("CodexPage", "Analysis settings"); strong: true; size: 19 }
            SettingRow {
                Layout.fillWidth: true; title: qsTranslate("CodexPage", "Model"); description: page.chosen.id || ""
                Choice {
                    objectName: "codexModel"; Accessible.name: qsTranslate("CodexPage", "Codex model")
                    model: page.names; enabled: page.enabledModule && page.catalog.length > 0
                    currentIndex: Math.max(0, page.names.indexOf(page.chosenModel))
                    onActivated: i => panel.chooseCodex(i ? page.names[i] : "", "")
                }
            }
            RowLayout {
                visible: page.modelOffset > 0 || !!page.snapshot.more_models
                MarvinButton { visible: page.modelOffset > 0; text: qsTranslate("CodexPage", "Back"); variant: "link"; onClicked: { page.modelOffset -= 16; page.load() } }
                MarvinButton { visible: !!page.snapshot.more_models; text: qsTranslate("CodexPage", "More models"); variant: "link"; onClicked: { page.modelOffset += 16; page.load() } }
            }
            Txt { Layout.fillWidth: true; text: qsTranslate("CodexPage", "Reasoning effort"); strong: true }
            Flow {
                objectName: "codexEffort"
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height
                visible: page.efforts.length > 1; spacing: 6
                Repeater {
                    model: page.efforts
                    MarvinButton {
                        required property int index
                        required property string modelData
                        objectName: "codexEffort-" + index
                        text: page.levels[index]; typeSize: 13; implicitHeight: 32
                        selected: modelData === (page.snapshot.selection?.effort || "")
                        glyph: selected ? "check" : ""
                        enabled: page.enabledModule
                        Accessible.role: Accessible.RadioButton
                        Accessible.checked: selected
                        Accessible.name: qsTranslate("CodexPage", "Reasoning effort · ") + text
                        onClicked: panel.chooseCodex(page.chosenModel, modelData)
                    }
                }
            }
            Txt {
                Layout.fillWidth: true; visible: page.efforts.length <= 1; color: Theme.muted; size: 14
                text: qsTranslate("CodexPage", "Reasoning effort data unavailable")
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt { text: qsTranslate("CodexPage", "Permissions"); strong: true; size: 16 }
            CodexGrant { Layout.fillWidth: true }
            GrantRow { Layout.fillWidth: true; grantName: "image"; description: qsTranslate("CodexPage", "Sharing each PNG requires local consent.") }
            Pair { Layout.fillWidth: true; label: qsTranslate("CodexPage", "Single-frame analysis"); value: page.snapshot.vision?.ready ? qsTranslate("CodexPage", "Available") : page.snapshot.vision?.reason === "codex_model" ? qsTranslate("CodexPage", "An image-capable model is required") : qsTranslate("CodexPage", "Unavailable") }
        }
    }
}
