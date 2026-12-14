import QtQuick
import QtCore as Core
import QtQuick.Layouts
import "ModulePages.js" as Pages

ColumnLayout {
    id: detail
    objectName: "moduleDetail"
    spacing: ed ? 12 : system && activeCategory === "files" ? 18 : 24
    readonly property var m: shell.modules.find(item => item.name === shell.moduleId) || ({})
    readonly property bool system: shell.moduleId === "system"
    readonly property bool ed: shell.moduleId === "edgpt"
    readonly property bool desktop: shell.moduleId === "desktop"
    readonly property var tabs: system ? [qsTranslate("ModuleDetail", "Equipment"), qsTranslate("ModuleDetail", "Disks"), qsTranslate("ModuleDetail", "Processes"), qsTranslate("ModuleDetail", "Startup"), qsTranslate("ModuleDetail", "Services"), qsTranslate("ModuleDetail", "Applications"), qsTranslate("ModuleDetail", "Network"),
                                          qsTranslate("ModuleDetail", "Events")] : ed ? [qsTranslate("ModuleDetail", "Summary"), qsTranslate("ModuleDetail", "Ship"), qsTranslate("ModuleDetail", "Materials"), qsTranslate("ModuleDetail", "Missions"), qsTranslate("ModuleDetail", "Sessions"),
                                                             qsTranslate("ModuleDetail", "Sources"), qsTranslate("ModuleDetail", "Notebook"), qsTranslate("ModuleDetail", "Flight")] : []
    Connections {
        target: shell
        function onModuleIdChanged() { detail.restoreCategory() }
    }
    property int tab: 0
    Core.Settings {
        id: systemNavigation
        location: panel.systemNavigationLocation
        property string selectedCategory: "hardware"
        property string scopeId: ""
    }
    function restoreCategory() {
        const saved = system ? systemNavigation.selectedCategory : ""
        const group = categories.findIndex(items => items.includes(saved))
        tab = group < 0 ? 0 : group
        categoryIndex = group < 0 ? 0 : categories[group].indexOf(saved)
    }
    Component.onCompleted: restoreCategory()
    property string selectedDisk: ""
    readonly property var fileScopes: m.file_scopes || []
    readonly property var savedScope: fileScopes.find(s => s.id === systemNavigation.scopeId)
    readonly property bool revokedScope: system && m.file_scopes !== undefined
        && !!systemNavigation.scopeId && !savedScope
    Timer {
        interval: 0; running: detail.revokedScope
        onTriggered: if (detail.revokedScope) systemNavigation.scopeId = ""
    }
    function driveKey(path) { return path.replace(/\\/g, "/").toLowerCase().split("/")[0] }
    readonly property var disks: panel.hardware.disks || []
    readonly property string drive: disks.some(d => d.path === selectedDisk) ? selectedDisk
        : (savedScope && disks.find(d => driveKey(d.path) === driveKey(savedScope.path))?.path) || disks[0]?.path || ""
    readonly property bool canReadGame: ed && m.state === "running" && panel.grants.some(g=>g.name==="edgpt_game" && g.enabled)
    readonly property string gameRevision: ed ? JSON.stringify([m.collector?.projection_revision, m.game_running]) : ""
    readonly property bool canReadTab: tab === 5 ? ed : canReadGame
    readonly property string sourceStamp: tab === 5 ? JSON.stringify([m.state,m.collector?.revision,m.collector?.done,m.collector?.total,m.collector?.scan_time,m.collector?.error,m.collector?.directory_error]) : ""
    onSourceStampChanged: if(visible && ed && tab===5 && !projectionTicket) updateProjection.restart()
    property double displayTime: Date.now()
    Timer {
        interval: 15000; repeat: true; running: detail.visible && detail.ed && detail.projection.state === "ready" && !detail.projection.last_known
        onTriggered: detail.displayTime = Date.now()
    }
    property int gameOffset: 0
    property int period: 7
    property string materialQuery: ""
    property string materialType: ""
    property var projection: ({})
    property string projectionTicket: ""
    function readGame() {
        if (!canReadTab || !visible || tab>5) return
        projectionTicket=panel.inspectPage("game_projection",{tab:tab,offset:gameOffset,period:period,query:materialQuery,material_type:materialType})
    }
    function resetGame() { projectionTicket="";projection=({});gameOffset=0;updateProjection.restart() }
    onTabChanged: { materialQuery=""; materialType=""; resetGame() }
    onCanReadGameChanged: resetGame()
    onGameRevisionChanged: if(canReadGame && visible && tab<5) updateProjection.restart()
    onVisibleChanged: if(visible) updateProjection.restart()
    Timer {id:updateProjection;interval:120;onTriggered:detail.readGame()}
    Connections {target:panel; function onInspectionReady(id,result){
        if(id===detail.projectionTicket && detail.canReadTab){detail.projectionTicket="";detail.projection=result}
    }}
    function observation(key) {
        if(ed) return projection.sections?.[key] || ({})
        return Pages.measurement(key,panel.hardware,m,disks,drive,panel.state)
    }
    MarvinButton {
        text: qsTranslate("ModuleDetail", "All modules")
        implicitHeight: 25
        glyph: "caret-left"
        variant: "link"
        onClicked: shell.go("modules")
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 14
        Layout.minimumHeight: 68
        Tile {
            glyph: m.icon || "cube"
            ink: Theme.moduleStyle(shell.moduleId).ink
            implicitWidth: 58
            implicitHeight: 58
        }
        Heading {
            Layout.fillWidth: true
            title: m.title || shell.moduleId
            subtitle: m.description || ""
        }
        Badge {
            text: m.state === "stopping" ? qsTranslate("ModuleDetail", "Disabling…") : m.state === "starting" ? qsTranslate("ModuleDetail", "Enabling…") : m.state === "degraded" ? qsTranslate("ModuleDetail", "Error") : m.paused ? qsTranslate("ModuleDetail", "Paused") : m.state === "running" ? qsTranslate("ModuleDetail", "Active") : qsTranslate("ModuleDetail", "Disabled")
            ink: m.state === "running" ? Theme.green : Theme.muted
        }
        Switcher {
            objectName: "moduleDetailSwitch"
            label: checked ? qsTranslate("ModuleDetail", "Disable module and revoke permissions") : qsTranslate("ModuleDetail", "Enable module")
            checked: !!m.paused || (detail.ed ? !!m.collecting : m.state === "running")
            enabled: !panel.action && !["starting", "stopping"].includes(m.state)
            onClicked: panel.module(shell.moduleId, !m.paused && (detail.ed ? !m.collecting : m.state !== "running"))
        }
    }
    ModuleInstrument { visible: !detail.desktop && shell.moduleId !== "codex" && !(detail.system && detail.activeCategory === "files"); module:detail.m; Layout.fillWidth:true }
    Notice {
        visible: m.state !== "running" && shell.moduleId !== "codex"
        Layout.fillWidth: true
        warning: true
        message: m.error || qsTranslate("ModuleDetail", "Module disabled. Background work stopped. History retained.")
    }
    Tabs {
        visible: tabs.length > 0
        Layout.bottomMargin: detail.system && detail.activeCategory === "files" ? 0 : 20
        labels: detail.tabs
        selected: detail.tab
        onPick: index => {
            detail.tab = index
            if (detail.system) systemNavigation.selectedCategory = detail.activeCategory
        }
        Layout.fillWidth: true
    }
    readonly property var volumeCards: observation("disks").cards || []
    readonly property var volume: volumeCards.find(row=>row.path === drive) || volumeCards[0] || ({})
    DriveCards {
        visible: detail.system && detail.tab === 1 && detail.activeCategory !== "files"
        Layout.fillWidth: true
        volumes: detail.volumeCards
        selected: detail.drive
        onChoose: path => {
            detail.selectedDisk = path
            if (!detail.savedScope || detail.driveKey(detail.savedScope.path) !== detail.driveKey(path))
                systemNavigation.scopeId = detail.fileScopes.find(s => detail.driveKey(s.path) === detail.driveKey(path))?.id || ""
        }
    }
    readonly property var categories: [["hardware","resources","gpu","temperatures"],["files","storage"],["processes"],["startup"],["services","scheduler"],["applications"],["adapters","connections","reachability"],["events"]]
    readonly property var names: ({startup:qsTranslate("ModuleDetail", "At Windows sign-in"),hardware:qsTranslate("ModuleDetail", "Configuration"),resources:qsTranslate("ModuleDetail", "Resources"),gpu:qsTranslate("ModuleDetail", "Graphics"),temperatures:qsTranslate("ModuleDetail", "Sensors"),files:qsTranslate("ModuleDetail", "File analysis"),storage:qsTranslate("ModuleDetail", "Drives"),processes:qsTranslate("ModuleDetail", "Process diagnostics"),services:qsTranslate("ModuleDetail", "Services"),scheduler:qsTranslate("ModuleDetail", "Scheduler"),applications:qsTranslate("ModuleDetail", "Installation sources"),adapters:qsTranslate("ModuleDetail", "Adapters"),connections:qsTranslate("ModuleDetail", "Connections"),reachability:qsTranslate("ModuleDetail", "Network availability"),events:qsTranslate("ModuleDetail", "System log")})
    property int categoryIndex: 0
    readonly property var availableCategories: categories[tab] || []
    readonly property string activeCategory: availableCategories[categoryIndex] || availableCategories[0] || ""
    Connections {target:detail;function onTabChanged(){detail.categoryIndex=0}}
    readonly property bool lifecycleTab: system && (tab === 2 || tab === 5)
    Loader {
        active: detail.lifecycleTab
        visible: active
        Layout.fillWidth: true
        sourceComponent: LifecyclePage { processes: detail.tab === 2; running: detail.m.state === "running" }
    }
    Loader {
        active: detail.system && detail.tab === 2 && detail.m.state === "running"
        visible: active; Layout.fillWidth: true
        sourceComponent: MonitorHistory {}
    }
    GridLayout {
        visible: detail.system && detail.tab === 0 && detail.m.state === "running"
        Layout.fillWidth: true; columns: width < 610 ? 1 : 3; uniformCellWidths: true
        Repeater { model: parent.visible ? 3 : 0
            MetricCard { Layout.fillWidth: true; spark: true }
        }
    }
    Tabs {visible:detail.system && detail.availableCategories.length>1 && detail.activeCategory !== "files";Layout.fillWidth:true
        labels:detail.availableCategories.map(k=>detail.names[k]);selected:detail.categoryIndex
        onPick: index => {
            detail.categoryIndex = index
            systemNavigation.selectedCategory = detail.activeCategory
        }
    }
    Loader {
        active:detail.system && !!detail.activeCategory; visible:active;Layout.fillWidth:true
        sourceComponent:InspectionPage {objectName:files?"section-storage":"section-"+category;category:detail.activeCategory;title:detail.names[category]||"";
            drive:detail.drive;scopes:detail.m.file_scopes||[];running:detail.m.state==="running"
            savedScope: systemNavigation.scopeId
            onScopeChosen: token => {
                systemNavigation.scopeId = token
                const selected = detail.fileScopes.find(s => s.id === token)
                if (selected) detail.selectedDisk = detail.disks.find(d => detail.driveKey(d.path) === detail.driveKey(selected.path))?.path || ""
            }
            onStorageRequested: { detail.categoryIndex = 1; systemNavigation.selectedCategory = "storage" }
        }
    }
    Loader {
        active: detail.system && detail.tab === 0 && detail.m.state === "running"
        visible: active; Layout.fillWidth: true; sourceComponent: MonitorSettings {}
    }
    Notice {
        visible:detail.ed && detail.tab<5;Layout.fillWidth:true
        message: !detail.canReadGame ? qsTranslate("ModuleDetail", "Enable EDGPT and allow reading game data to see game views.") :
            detail.projection.error ? Theme.error(detail.projection.error) : detail.projection.state==="empty" ? qsTranslate("ModuleDetail", "No Commander sessions archived yet. Check the folder in Sources.") :
            detail.projection.state==="ready" ? (detail.projection.last_known?qsTranslate("ModuleDetail", "Last known state"):qsTranslate("ModuleDetail", "Observed session"))+" · "+Theme.observationTime(detail.projection.observed_at) : qsTranslate("ModuleDetail", "Loading game views…")
    }
    Loader {
        Layout.fillWidth: true
        active: detail.ed && detail.tab === 1 && detail.canReadGame && detail.projection.state === "ready"
        visible: active
        sourceComponent: ShipCard { ship: detail.observation("loadout") }
    }
    Loader {
        Layout.fillWidth: true; active: detail.ed && detail.tab === 1 && detail.canReadGame; visible: active
        sourceComponent: ShipEquipment { groups: detail.observation("modules").groups || [] }
    }
    Loader {
        Layout.fillWidth: true; active: detail.ed && detail.tab === 3 && detail.canReadGame; visible: active
        sourceComponent: MissionDeck { missions: detail.observation("missions").missions || []; displayTime: detail.displayTime }
    }
    RowLayout {visible:detail.ed && detail.tab===4;Layout.fillWidth:true
        Txt {text:qsTranslate("ModuleDetail", "Period");color:Theme.muted}
        Choice {model:[qsTranslate("ModuleDetail", "7 days"),qsTranslate("ModuleDetail", "30 days"),qsTranslate("ModuleDetail", "Full history")];currentIndex:[7,30,0].indexOf(detail.period);onActivated:index=>{detail.period=[7,30,0][index];detail.gameOffset=0;detail.readGame()}}
    }
    Repeater {
        model: (ed && tab<5) ? Pages.groups(shell.moduleId, detail.tab) : []
        GridLayout {
            required property var modelData
            Layout.fillWidth: true
            columns: detail.width < 820 ? (modelData.length >= 3 ? 2 : 1) : modelData.length
            uniformCellWidths: true
            rowSpacing: 16
            columnSpacing: 16
            Repeater {
                model: parent.modelData
                ProviderSection {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    spec: modelData
                    observation: detail.observation(spec.id)
                    moduleEnabled: detail.ed ? !!detail.m.collecting : detail.m.state === "running"
                    stage: ""
                    onFilterMaterials: (query, category) => {
                        detail.materialQuery=query
                        detail.materialType=["","Raw","Manufactured","Encoded"][category] || ""
                        detail.gameOffset=0
                        updateProjection.restart()
                    }
                    onOpenTab: index => detail.tab = index
                }
            }
        }
    }
    Loader {
        Layout.fillWidth: true
        active: detail.ed && detail.tab === 0 && detail.canReadGame && detail.projection.state === "ready"
        visible: active
        sourceComponent: CommanderProfile { profile: detail.observation("commander") }
    }
    Loader {
        Layout.fillWidth: true; active: detail.ed && detail.tab === 4 && detail.canReadGame; visible: active
        sourceComponent: FlightSessions { rows: detail.observation("sessions").chart || []; activity: detail.observation("sessions").activity || [] }
    }
    RowLayout {visible:detail.ed && detail.tab<5 && (detail.gameOffset>0 || detail.projection.next_offset!=null)
        MarvinButton {text:qsTranslate("ModuleDetail", "Back");enabled:detail.gameOffset>0;onClicked:{detail.gameOffset=Math.max(0,detail.gameOffset-20);detail.readGame()}}
        MarvinButton {text:qsTranslate("ModuleDetail", "Next");enabled:detail.projection.next_offset!=null;onClicked:{detail.gameOffset=detail.projection.next_offset;detail.readGame()}}
    }
    Loader {
        active: detail.ed && detail.tab === 5
        visible: active
        Layout.fillWidth: true
        sourceComponent: EdSources { module: detail.m; stats:detail.projection.stats || ({}) }
    }
    Loader {
        active: detail.ed && detail.tab === 7
        visible: active
        Layout.fillWidth: true
        source: active ? "GameplayPage.qml" : ""
    }
    Notebook {
        visible: detail.ed && detail.tab === 6
        Layout.fillWidth: true
        entries: []
    }
    Loader {
        active: shell.moduleId === "codex"
        visible: active
        Layout.fillWidth: true
        source: active ? "CodexPage.qml" : ""
    }
    Repeater {
        model: ["system", "desktop", "edgpt", "codex", "dot"].includes(shell.moduleId)
               ? [] : panel.grants.filter(grant => grant.owner === shell.moduleId)
        GrantRow {
            required property var modelData
            Layout.fillWidth: true
            grantName: modelData.name
        }
    }
    DesktopPage {
        visible: desktop
        Layout.fillWidth: true
    }
    ColumnLayout {
        Layout.fillWidth: true
        Disclosure {
            visible: detail.system || detail.ed || detail.desktop || shell.moduleId === "codex"
            Layout.fillWidth: true; title: qsTranslate("ModuleDetail", "Data source")
            Pair {
                Layout.fillWidth: true; label: qsTranslate("ModuleDetail", "Source")
                value: detail.ed ? qsTranslate("ModuleDetail", "Elite Dangerous Journals and Status.json") : detail.desktop ? qsTranslate("ModuleDetail", "Windows desktop") : detail.system ? (detail.activeCategory === "files" ? qsTranslate("ModuleDetail", "Check selected drive or folder") : qsTranslate("ModuleDetail", "Windows diagnostics")) : "Codex"
            }
            Pair {
                visible: !detail.desktop; Layout.fillWidth: true; label: detail.system && detail.activeCategory === "files" ? qsTranslate("ModuleDetail", "Results") : qsTranslate("ModuleDetail", "Storage")
                value: detail.ed ? "edgpt.sqlite" : detail.system ? (detail.activeCategory === "files" ? qsTranslate("ModuleDetail", "In memory for this Marvin session") : "system.sqlite") : "codex.sqlite"
            }
        }
        MarvinButton {
            text: qsTranslate("ModuleDetail", "Tools and access")
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.go("settings", "", 1)
        }
    }
}
