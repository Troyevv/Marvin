import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: view
    required property string category
    required property string title
    required property string drive
    required property var scopes
    required property string savedScope
    required property bool running
    signal scopeChosen(string token)
    signal storageRequested()
    readonly property var matching: scopes
    readonly property int selectedScope: {
        const saved = scopes.findIndex(s => s.id === savedScope)
        return saved >= 0 ? saved : Math.max(0, scopes.findIndex(s => s.default))
    }
    readonly property var scope: scopes[selectedScope] || ({})
    readonly property string folder: scope.path || ""
    readonly property string scopeToken: scope.id || ""
    readonly property bool shown: visible && !!Window.window && Window.window.visible && Window.window.visibility !== Window.Minimized
    property var result: ({})
    property string ticket: ""
    property int offset: 0
    property string job: ""
    property string snapshot: ""
    property string query: ""
    property string group: ""
    readonly property bool inventory: category === "hardware"
    readonly property bool extended: ["resources", "processes", "applications"].includes(category)
    readonly property bool files: category === "files"
    readonly property var summary: result.summary || ({})
    readonly property bool pendingJob: ["queued", "running", "cancelling"].includes(result.state)
    function allowed(name) { return panel.grants.some(g => g.name === name && g.enabled) }
    readonly property bool readable: running && allowed("system_inventory")
        && (!["adapters", "connections", "reachability"].includes(category) || allowed("system_network"))
        && (category !== "events" || allowed("system_event_metadata"))
    readonly property bool canStart: readable && allowed("jobs")
    function fetch(action, pulse, paging) {
        if (files || !shown || !readable || !category) return
        let payload = {category: category, action: action, drive: drive, offset: offset, query: query}
        if (category === "events" && eventLevel.currentIndex > 0) payload.events = {level: [0, 2, 1, 3, 4, 5][eventLevel.currentIndex]}
        if (job && action === "read") payload.job = job
        if (snapshot && pulse) payload.known = snapshot
        if (inventory && (paging || (offset > 0 && !pulse)) && result.snapshot && !result.failed_attempt)
            payload.snapshot = result.snapshot.snapshot_id
        ticket = panel.inspectPage("system_inspection", payload)
    }
    Timer { id: readSelection; interval: 0; onTriggered: view.fetch("read") }
    function reset() {
        readSelection.stop(); poll.stop(); searchDelay.stop(); ticket = ""; job = ""; snapshot = ""; offset = 0; result = ({})
        if (shown && readable && !files) readSelection.restart()
    }
    function refresh() { offset = 0; job = ""; snapshot = ""; fetch("collect") }
    function filter(source = "") {
        searchDelay.stop()
        group = source
        if (source) search.text = ""
        offset = 0
        query = source ? "[" + source + "]" : search.text
        fetch("read")
    }
    Timer { id: searchDelay; interval: 150; onTriggered: view.filter() }
    Timer { id: poll; interval: 800; onTriggered: if (!view.ticket) view.fetch("read", true) }
    onCategoryChanged: { group = ""; query = ""; if (search) search.text = ""; reset() }
    onReadableChanged: reset()
    onShownChanged: reset()
    Component.onCompleted: reset()
    Connections {
        target: panel
        function onInspectionPulse() {
            if (view.inventory && view.offset > 0) return
            if (view.shown && view.readable && !view.files && !view.ticket && !view.pendingJob) view.fetch("read", true)
        }
        function onInspectionReady(id, data) {
            if (id !== view.ticket || !view.readable || !view.shown || view.files) return
            view.ticket = ""
            if (data.unchanged) {
                if (data.monitoring !== undefined && (data.monitoring !== view.result.monitoring || data.stale !== view.result.stale))
                    view.result = Object.assign({}, view.result, {monitoring: data.monitoring, stale: data.stale})
                return
            }
            if (view.inventory && data.snapshot && data.snapshot_id === view.snapshot && view.result.stale)
                data.stale = true
            view.result = data
            if (data.job) view.job = data.job
            if (data.snapshot_id) { view.snapshot = data.snapshot_id; view.job = "" }
            if (view.pendingJob) poll.restart()
        }
    }
    spacing: 12
    // Keep this bounded page across System category changes; hidden views do no
    // reads. The runtime owns scan lifetime, including after the panel closes.
    FileAnalysisView {
        visible: view.files; Layout.fillWidth: true
        selection: view.scopeToken; folder: view.folder; scopes: view.scopes; running: view.running
        onScopeChosen: token => view.scopeChosen(token)
        onStorageRequested: view.storageRequested()
    }
    SectionTitle { visible: !view.files; Layout.fillWidth: true; title: view.title
        subtitle: view.result.snapshot?.completed_at ? qsTranslate("InspectionPage", "Observation · ") + Theme.observationTime(view.result.snapshot.completed_at) : qsTranslate("InspectionPage", "Saved Windows observations") }
    Flow {
        visible: !view.files; Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
        MarvinButton { objectName: "collect-" + view.category; text: view.extended ? qsTranslate("InspectionPage", "Detailed diagnostics") : qsTranslate("InspectionPage", "Refresh")
            glyph: "arrows-clockwise"; enabled: view.canStart && !view.ticket && !view.pendingJob; onClicked: view.refresh() }
        MarvinButton { objectName: "cancel-inspection"; visible: view.pendingJob; text: qsTranslate("InspectionPage", "Cancel"); enabled: !!view.job && view.result.state !== "cancelling"; onClicked: panel.cancelJob(view.job) }
    }
    Notice {
        Layout.fillWidth: true; visible: !view.files && !!message
        warning: !!view.result.error || !view.readable || !!view.summary.partial
        message: !view.running ? qsTranslate("InspectionPage", "System disabled.") : !view.readable ? qsTranslate("InspectionPage", "In access settings, allow ")
            + (view.category === "events" ? qsTranslate("InspectionPage", "diagnostics and event log metadata") : ["adapters", "connections", "reachability"].includes(view.category) ? qsTranslate("InspectionPage", "diagnostics and network information") : qsTranslate("InspectionPage", "hardware and software diagnostics")) + "."
            : view.result.error ? Theme.error(view.result.error)
            : view.pendingJob ? Theme.status(view.result.state) + qsTranslate("InspectionPage", " · sources: ") + (view.result.current || 0) + " / " + (view.result.total || "—")
            : view.result.monitoring === false ? qsTranslate("InspectionPage", "Background collection off for this category.")
            : view.result.failed_attempt ? qsTranslate("InspectionPage", "Collection ") + Theme.observationTime(view.result.failed_attempt.completed_at) + qsTranslate("InspectionPage", " failed. Showing last available observation.")
            : view.result.stale ? qsTranslate("InspectionPage", "Last observation stale. Showing saved data.")
            : view.result.state === "empty" ? (view.extended ? "" : qsTranslate("InspectionPage", "Waiting for first Windows observation."))
            : view.ticket && !view.snapshot ? qsTranslate("InspectionPage", "Reading data…")
            : view.result.state === "cancelled" ? qsTranslate("InspectionPage", "Collection cancelled.") : view.summary.partial ? qsTranslate("InspectionPage", "Paths excluded: ") + Object.entries(view.summary.skipped || {}).map(x => view.reason(x[0]) + " · " + x[1]).join(", ") : ""
    }
    function reason(code) {
        return ({component_missing:qsTranslate("InspectionPage", "sensor component missing"),component_incompatible:qsTranslate("InspectionPage", "incompatible component version"),driver_unavailable:qsTranslate("InspectionPage", "signed driver unavailable"),namespace_missing:qsTranslate("InspectionPage", "WMI namespace unregistered"),class_missing:qsTranslate("InspectionPage", "WMI class unregistered"),access_denied:qsTranslate("InspectionPage", "Windows denied access"),no_sensor:qsTranslate("InspectionPage", "sensor missing"),not_reported:qsTranslate("InspectionPage", "source provided no value"),unsupported:qsTranslate("InspectionPage", "source unsupported"),source_unavailable:qsTranslate("InspectionPage", "source unavailable"),timeout:qsTranslate("InspectionPage", "timed out"),size_limit:qsTranslate("InspectionPage", "result limit"),invalid_source_data:qsTranslate("InspectionPage", "invalid data"),protected:qsTranslate("InspectionPage", "protected paths"),entry_unavailable:qsTranslate("InspectionPage", "file unavailable"),directory_unavailable:qsTranslate("InspectionPage", "folder unavailable"),reparse_point:qsTranslate("InspectionPage", "reparse points"),different_volume:qsTranslate("InspectionPage", "different volume")})[code] || code
    }
    function bytes(n) { if(n==null)return "—"; if(n<1024)return n+qsTranslate("InspectionPage", " B"); if(n<1048576)return (n/1024).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1)+qsTranslate("InspectionPage", " KiB"); if(n<1073741824)return (n/1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1)+qsTranslate("InspectionPage", " MiB");return (n/1073741824).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2)+qsTranslate("InspectionPage", " GiB") }
    function measurement(m) {
        const labels={fan_speed:qsTranslate("InspectionPage", "Fan speed"),voltage:qsTranslate("InspectionPage", "Voltage"),power:qsTranslate("InspectionPage", "Power"),free:qsTranslate("InspectionPage", "Free"),capacity:qsTranslate("InspectionPage", "Capacity"),working_set:qsTranslate("InspectionPage", "Working set"),temperature:qsTranslate("InspectionPage", "Temperature"),clock:qsTranslate("InspectionPage", "Frequency"),cores:qsTranslate("InspectionPage", "Cores"),logical_processors:qsTranslate("InspectionPage", "Logical processors"),gpu_load:qsTranslate("InspectionPage", "GPU usage"),cpu_load:qsTranslate("InspectionPage", "CPU usage"),cpu_min_interval_load:qsTranslate("InspectionPage", "Minimum load"),cpu_sample_duration:qsTranslate("InspectionPage", "Interval"),ram_total:qsTranslate("InspectionPage", "Total RAM"),ram_available:qsTranslate("InspectionPage", "Available RAM"),vram_total:qsTranslate("InspectionPage", "Video memory"),vram_used:qsTranslate("InspectionPage", "Video memory used"),latency:qsTranslate("InspectionPage", "Latency"),link_speed:qsTranslate("InspectionPage", "Speed"),uptime:qsTranslate("InspectionPage", "Uptime"),wear:qsTranslate("InspectionPage", "Wear"),power_on:qsTranslate("InspectionPage", "Power-on hours"),read_uncorrected:qsTranslate("InspectionPage", "Read errors"),write_uncorrected:qsTranslate("InspectionPage", "Write errors"),kernel_cpu_time:qsTranslate("InspectionPage", "Kernel time"),user_cpu_time:qsTranslate("InspectionPage", "User time")}
        const units={rpm:qsTranslate("InspectionPage", " rpm"),volts:qsTranslate("InspectionPage", " V"),watts:qsTranslate("InspectionPage", " W"),percent:" %",celsius:" °C",seconds:qsTranslate("InspectionPage", " s"),ms:qsTranslate("InspectionPage", " ms"),MHz:qsTranslate("InspectionPage", " MHz"),Mbps:qsTranslate("InspectionPage", " Mbps"),hours:qsTranslate("InspectionPage", " h"),count:""}
        if (m.name === "uptime" && m.unit === "seconds" && m.value != null) {
            const total = Math.floor(m.value)
            const days = Math.floor(total / 86400)
            const clock = [Math.floor(total / 3600) % 24, Math.floor(total / 60) % 60, total % 60]
                .map(n => String(n).padStart(2, "0")).join(":")
            return labels.uptime + " · " + (days ? days + qsTranslate("InspectionPage", " d ") : "") + clock
        }
        return (labels[m.name]||m.name)+" · "+(m.value==null?reason(m.reason): m.unit==="bytes"?bytes(m.value):Number(m.value.toFixed(2)).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2)+(units[m.unit]||""))
    }
    function details(r) {
        let role=({user:qsTranslate("InspectionPage", "User volume"),system:qsTranslate("InspectionPage", "Windows volume"),service:qsTranslate("InspectionPage", "System partition"),recovery:qsTranslate("InspectionPage", "Recovery partition"),unknown:qsTranslate("InspectionPage", "Unknown purpose")})[r.volume_role]
        let values=[r.kind==="volume"?role:null,r.publisher,r.version,r.manufacturer,r.filesystem,r.health,r.state,r.start_mode,r.local_address,r.remote_address]
        if(r.pid!=null)values.push("PID "+r.pid)
        if(r.created_at)values.push(qsTranslate("InspectionPage", "Start ")+Theme.observationTime(r.created_at))
        if(r.event_id!=null)values.push(qsTranslate("InspectionPage", "Event ")+r.event_id,["",qsTranslate("InspectionPage", "Critical"),qsTranslate("InspectionPage", "Error"),qsTranslate("InspectionPage", "Warning"),qsTranslate("InspectionPage", "Information"),qsTranslate("InspectionPage", "Verbose")][r.level],Theme.observationTime(r.event_time))
        return values.concat((r.metrics||[]).map(measurement)).filter(Boolean).join("   ·   ")
    }
    RowLayout {
        visible: !view.files && view.readable && !!view.snapshot; Layout.fillWidth: true
        Choice { id: eventLevel; objectName: "levelFilter"; visible: view.category === "events"; model: [qsTranslate("InspectionPage", "All levels"), qsTranslate("InspectionPage", "Error"), qsTranslate("InspectionPage", "Critical"), qsTranslate("InspectionPage", "Warning"), qsTranslate("InspectionPage", "Information"), qsTranslate("InspectionPage", "Verbose")]; onActivated: view.filter() }
        Entry { id: search; objectName: "filter-" + view.category; onTextEdited: searchDelay.restart(); Layout.fillWidth: true; maximumLength: 128; placeholderText: view.inventory ? qsTranslate("InspectionPage", "Model, slot or driver") : qsTranslate("InspectionPage", "Search by name"); onAccepted: view.filter() }
        MarvinButton { glyph: "magnifying-glass"; hint: qsTranslate("InspectionPage", "Find"); onClicked: view.filter() }
    }
    Flow {
        visible: view.inventory && view.readable && !!view.snapshot
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 6
        Repeater {
            model: [["", qsTranslate("InspectionPage", "All")], ["processor","CPU"], ["board",qsTranslate("InspectionPage", "Motherboard")], ["bios","BIOS"],
                    ["dimm",qsTranslate("InspectionPage", "RAM")], ["monitor",qsTranslate("InspectionPage", "Monitors")], ["pnp",qsTranslate("InspectionPage", "Devices")]]
            MarvinButton {
                required property var modelData
                objectName: "hardware-filter-" + modelData[0]
                text: modelData[1]; typeSize: 14
                selected: modelData[0] ? view.group === modelData[0] : !view.query
                count: view.result.snapshot?.sources?.find(s => s.source === modelData[0])?.rows ?? null
                onClicked: { search.text = ""; view.filter(modelData[0]) }
            }
        }
    }
    Loader { active: !view.files && view.readable; visible: active; Layout.fillWidth: true
        sourceComponent: SystemObservations { inspection: view }
    }
    RowLayout { visible: !view.files && (view.offset > 0 || view.result.next_offset != null)
        MarvinButton { text: qsTranslate("InspectionPage", "Back"); enabled: view.offset > 0; onClicked: { view.offset = Math.max(0, view.offset - 15); view.fetch("read", false, true) } }
        MarvinButton { text: qsTranslate("InspectionPage", "Next"); enabled: view.result.next_offset != null; onClicked: { view.offset = view.result.next_offset; view.fetch("read", false, true) } }
    }
}

