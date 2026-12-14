import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: view
    objectName: "lifecyclePage"
    required property bool processes
    required property bool running
    readonly property string kind: processes ? "processes" : "applications"
    function origin(source) {
        return ({HKCU32:qsTranslate("LifecyclePage", "User · 32-bit"), HKCU64:qsTranslate("LifecyclePage", "User · 64-bit"),
                 HKLM32:qsTranslate("LifecyclePage", "Machine · 32-bit"), HKLM64:qsTranslate("LifecyclePage", "Machine · 64-bit"),
                 appx:qsTranslate("LifecyclePage", "AppX package")})[source] || source || ""
    }
    function grant(name) { return panel.grants.some(g => g.name === name && g.enabled) }
    readonly property bool readable: running && grant("system_app_inventory")
    readonly property bool controls: grant("operations") && grant("system_app_control")
    property var page: ({})
    property string ticket: ""
    property int offset: 0
    property string chosen: ""
    readonly property int selected: (page.items || []).findIndex(r => r.target_id === chosen)
    readonly property string order: processes ? ["cpu","ram","io","gpu","name"][sort.currentIndex] || "cpu" : ""
    ListModel { id: targets }
    function syncTargets(rows) {
        const y = list.contentY
        for (let i=0; i<rows.length; ++i) {
            const id = rows[i].target_id
            if (i < targets.count && targets.get(i).targetKey === id) continue
            let j = i + 1
            while (j < targets.count && targets.get(j).targetKey !== id) ++j
            if (j >= targets.count) targets.insert(i,{targetKey:id})
            else targets.move(j,i,1)
        }
        if (targets.count > rows.length) targets.remove(rows.length,targets.count-rows.length)
        list.contentY = Math.max(list.originY, Math.min(y,list.originY+Math.max(0,list.contentHeight-list.height)))
    }
    Connections {
        target: panel
        function onInspectionPulse() {
            if (!view.readable || !view.visible || view.ticket || poll.running) return
            if (view.processes) view.loadPage(view.offset, true)
            else if (panel.hardware.applicationRevision && panel.hardware.applicationRevision !== view.page.snapshot)
                view.ticket = panel.systemTargets(view.kind, search.text, view.offset, panel.hardware.applicationRevision, "")
        }
    }

    readonly property var row: page.items?.[selected] || ({})
    readonly property bool narrow: width < 780
    readonly property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("system").ink
    readonly property real peak: Math.max(1, ...(page.items || []).map(r => r.memory_bytes || 0))
    function loadPage(position, fresh) {
        if (!readable) return
        offset = position
        ticket = panel.systemTargets(kind, search.text, offset, fresh ? "" : page.snapshot || "", order)
    }
    Timer {
        id: poll
        property string snapshot: ""
        interval: 400
        onTriggered: if (view.readable && view.visible) {
            view.ticket = panel.systemTargets(view.kind, search.text, view.offset, snapshot, view.order)
        }
    }
    function reset() {
        poll.stop()
        ticket = ""; page = ({}); chosen = ""; targets.clear(); offset = 0
        if (readable) {
            const revision = processes ? "" : panel.hardware.applicationRevision
            if (revision) ticket = panel.systemTargets(kind, search.text, 0, revision, order)
            else loadPage(0, true)
        }
    }
    onReadableChanged: Qt.callLater(reset)
    onKindChanged: { search.clear(); Qt.callLater(reset) }
    Component.onCompleted: Qt.callLater(reset)
    Connections {
        target: panel
        function onSystemTargetsReady(key, result) {
            if (key !== view.ticket || !view.readable) return
            if (result.collecting) {
                poll.snapshot = result.collecting; poll.restart()
            } else {
                view.ticket = ""
                view.page = result
                view.syncTargets(result.items || [])
                if (!view.chosen && result.items?.length) view.chosen = result.items[0].target_id
            }
        }
    }
    spacing: 14
    RowLayout {
        Layout.fillWidth: true
        Tile { glyph: view.processes ? "circuitry" : "package"; ink: view.ink }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 2
            Txt { text: view.processes ? qsTranslate("LifecyclePage", "Process manager") : qsTranslate("LifecyclePage", "Application catalogue"); size: 23; strong: true; Layout.fillWidth: true }
            Txt { text: view.page.observed_at ? qsTranslate("LifecyclePage", "Windows snapshot · ") + Theme.observationTime(view.page.observed_at) : qsTranslate("LifecyclePage", "Current Windows session"); color: Theme.muted; size: 13 }
        }
        MarvinButton { glyph: "arrows-clockwise"; hint: qsTranslate("LifecyclePage", "Refresh list"); enabled: view.readable && !view.ticket; onClicked: view.loadPage(0, true) }
    }
    Notice {
        visible: !view.readable || !!view.page.error || (view.page.limitations || []).length > 0
        Layout.fillWidth: true
        warning: true
        message: !view.running ? qsTranslate("LifecyclePage", "System disabled.") : !view.readable ? qsTranslate("LifecyclePage", "In access settings, allow viewing processes and apps including launch paths.")
            : view.page.error ? Theme.error(view.page.error) : view.page.limitations?.includes("unsupported")
              ? qsTranslate("LifecyclePage", "Inventory available on Windows.") : qsTranslate("LifecyclePage", "Some sources unavailable · ") + (view.page.limitations || []).join(", ")
    }
    GridLayout {
        visible: view.readable && !view.page.error
        Layout.fillWidth: true
        columns: view.narrow ? 1 : 2
        columnSpacing: 14; rowSpacing: 12
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 620
            Layout.alignment: Qt.AlignTop
            pad: 14; spacing: 9
            RowLayout {
                Layout.fillWidth: true
                Entry {
                    id: search
                    Layout.fillWidth: true
                    maximumLength: 128
                    placeholderText: view.processes ? qsTranslate("LifecyclePage", "Name or PID") : qsTranslate("LifecyclePage", "Name or publisher")
                    Accessible.name: placeholderText
                    onAccepted: view.loadPage(0, !view.page.snapshot)
                }
                Choice { id: sort; visible:view.processes; model:["CPU",qsTranslate("LifecyclePage", "Memory"),qsTranslate("LifecyclePage", "I/O"),"GPU",qsTranslate("LifecyclePage", "Name")]; Accessible.name:qsTranslate("LifecyclePage", "Sort processes")
                    onActivated: { view.offset=0; view.loadPage(0,true) } }
                MarvinButton { glyph: "magnifying-glass"; hint: qsTranslate("LifecyclePage", "Find"); enabled: !view.ticket; onClicked: view.loadPage(0, !view.page.snapshot) }
            }
            RowLayout {
                Layout.fillWidth: true
                Txt { text: qsTranslate("LifecyclePage", "FOUND"); size: 11; font.letterSpacing: 1.2; color: Theme.muted }
                Txt { text: view.page.total ?? "—"; strong: true; color: view.ink }
                Item { Layout.fillWidth: true }
                Txt { text: view.processes ? qsTranslate("LifecyclePage", "CPU · working set") : qsTranslate("LifecyclePage", "Installation source"); color: Theme.muted; size: 12 }
            }
            Txt {
                visible: !view.page.items?.length; Layout.fillWidth: true
                text: view.ticket ? qsTranslate("LifecyclePage", "Getting list…") : qsTranslate("LifecyclePage", "No matching entries.")
                color: Theme.muted
            }
            ListView {
                id: list
                clip: true
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(contentHeight, view.narrow ? 165 : 305)
                model: targets
                currentIndex: view.selected
                ScrollBar.vertical: MarvinScrollBar {}
                delegate: ItemDelegate {
                    id: item
                    required property string targetKey
                    required property int index
                    readonly property var modelData: view.page.items?.find(r => r.target_id === targetKey) || ({})
                    width: list.width - 7; height: 54
                    hoverEnabled: true
                    Accessible.name: modelData.name
                    onClicked: view.chosen = targetKey
                    background: Rectangle {
                        radius: 5; color: item.index === view.selected ? Theme.selected : item.hovered ? Theme.hover : "transparent"
                        border.color: item.visualFocus ? view.ink : "transparent"
                        Rectangle { visible: item.index === view.selected; width: 3; height: 28; anchors.verticalCenter: parent.verticalCenter; color: view.ink; radius: 1 }
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        Glyph { symbol: view.processes ? "cpu" : "package"; color: item.index === view.selected ? view.ink : Theme.muted }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Txt { Layout.fillWidth: true; text: item.modelData.name; strong: true; size: 15; maximumLineCount: 1; elide: Text.ElideRight }
                            Txt { Layout.fillWidth: true; text: view.processes ? "PID " + item.modelData.pid : item.modelData.publisher || qsTranslate("LifecyclePage", "Publisher unknown"); color: Theme.muted; size: 12; maximumLineCount: 1; elide: Text.ElideRight }
                        }
                        ColumnLayout {
                            Layout.maximumWidth: item.width * .37
                            Txt { Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; text: view.processes ? (item.modelData.cpu == null ? "—" : item.modelData.cpu.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1)+" %") + "   ·   " + (item.modelData.memory_bytes == null ? "—" : (item.modelData.memory_bytes / 1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1) + qsTranslate("LifecyclePage", " MiB")) : view.origin(item.modelData.source); size: 13; color: Theme.muted; maximumLineCount: 1; elide: Text.ElideRight }
                            Bar { visible: view.processes && item.modelData.memory_bytes != null; Layout.alignment: Qt.AlignRight; Layout.preferredWidth: 62; implicitHeight: 3; value: 100 * (item.modelData.memory_bytes || 0) / view.peak; ink: view.ink }
                        }
                    }
                }
            }
            RowLayout {
                visible: view.offset > 0 || view.page.next_offset != null
                Layout.fillWidth: true
                MarvinButton { glyph: "caret-left"; hint: qsTranslate("LifecyclePage", "Previous page"); enabled: view.offset > 0 && !view.ticket; onClicked: view.loadPage(Math.max(0,view.offset-20), false) }
                Txt { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; color: Theme.muted; text: (view.offset+1) + "–" + (view.offset+(view.page.items || []).length) + qsTranslate("LifecyclePage", " of ") + (view.page.total || 0) }
                MarvinButton { glyph: "caret-right"; hint: qsTranslate("LifecyclePage", "Next page"); enabled: view.page.next_offset != null && !view.ticket; onClicked: view.loadPage(view.page.next_offset, false) }
            }
        }
        Card {
            visible: !!view.row.name
            Layout.fillWidth: true; Layout.preferredWidth: 340; Layout.alignment: Qt.AlignTop
            pad: 18; spacing: 12
            color: Qt.tint(Theme.surface, Qt.rgba(view.ink.r,view.ink.g,view.ink.b,.045))
            RowLayout {
                Layout.fillWidth: true
                Glyph { symbol: view.processes ? "crosshair" : "package"; color: view.ink }
                Txt { text: view.processes ? qsTranslate("LifecyclePage", "Selected process") : qsTranslate("LifecyclePage", "Selected application"); color: view.ink; size: 13; Layout.fillWidth: true }
            }
            Txt { Layout.fillWidth: true; text: view.row.name || ""; size: 21; strong: true }
            Txt { Layout.fillWidth: true; text: [view.origin(view.row.source), view.row.version, view.row.pid ? "PID " + view.row.pid : ""].filter(Boolean).join("  ·  "); color: Theme.muted; size: 13 }
            Txt { Layout.fillWidth: true; visible: !!text; text: view.row.executable || view.row.publisher || ""; wrapMode: Text.WrapAnywhere; size: 14 }
            Txt { Layout.fillWidth:true; visible:view.processes; color:Theme.muted
                text:qsTranslate("LifecyclePage", "I/O: ") + (view.row.io == null ? qsTranslate("LifecyclePage", "No reading") : (view.row.io/1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2)+qsTranslate("LifecyclePage", " MiB/s")) }
            Txt { Layout.fillWidth:true; visible:view.processes; color:Theme.muted
                text:view.row.gpu == null ? qsTranslate("LifecyclePage", "Process GPU: no driver reading") : qsTranslate("LifecyclePage", "Process GPU: ")+view.row.gpu+" %" }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt {
                visible: !(view.row.actions || []).length || !view.controls
                Layout.fillWidth: true; size: 14; color: Theme.muted
                text: !(view.row.actions || []).length ? (view.processes ? qsTranslate("LifecyclePage", "Controls unavailable for this process.") : qsTranslate("LifecyclePage", "Manage manually in Windows Settings."))
                    : qsTranslate("LifecyclePage", "Allow app management and system operations to prepare a plan.")
            }
            Flow {
                Layout.fillWidth: true; spacing: 8
                Repeater {
                    model: view.row.actions || []
                    MarvinButton {
                        required property string modelData
                        enabled: view.controls && !view.ticket
                        text: ({launch:qsTranslate("LifecyclePage", "Launch"), close:qsTranslate("LifecyclePage", "Close application"), terminate:qsTranslate("LifecyclePage", "Force quit"), uninstall:qsTranslate("LifecyclePage", "Uninstall application")})[modelData]
                        variant: ["terminate","uninstall"].includes(modelData) ? "danger" : "primary"
                        onClicked: panel.systemPlan(view.row.target_id, modelData)
                    }
                }
            }
        }
    }
}
