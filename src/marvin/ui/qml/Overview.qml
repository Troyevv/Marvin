import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "InitiativeView.js" as View

ColumnLayout {
    id: overview
    objectName: "systemOverview"
    property alias dotBerth: companionSlot
    readonly property var initiative: panel.dot.initiative || ({})
    readonly property var stats: initiative.stats || ({})
    readonly property var reports: View.latestReports(initiative, panel.dot.requests, Theme)
    readonly property var working: View.runningResearch(initiative, panel.dot.requests, shell.eventClock/1000)
    readonly property var activity: {
        let rows = View.rows(initiative,Theme)
        for (const r of panel.latest) {
            if (r.kind === "message" && rows.some(i => i.message === r.object_id)) continue
            if (r.event?.startsWith("step.") || r.title === r.event) continue
            rows.push({kind:r.event?.startsWith("operation.") ? "operation" : "event",
                       state:r.delivery, at:Date.parse(r.at)/1000, title:r.title, status:r.delivery ? Theme.status(r.delivery) : r.summary, audit:r})
        }
        return rows.sort((a,b) => b.at-a.at).slice(0,5)
    }
    function openDot(section, pending) {
        shell.dotTab = 4
        shell.initiativeSection = section
        shell.initiativePendingOnly = pending
        shell.go("modules","dot")
    }
    MarvinButton {
        visible: panel.state.onboarding?.mode === "paused"
        text: qsTranslate("Overview", "Continue Marvin setup")
        onClicked: shell.go("onboarding")
    }
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.maximumWidth: overview.width * .64; text: qsTranslate("Overview", "System overview"); size: overview.width < 450 ? 24 : 30; strong: true }
        Badge { text: panel.state.pid && !panel.errorText ? qsTranslate("Overview", "Online") : qsTranslate("Overview", "Offline"); ink: panel.state.pid && !panel.errorText ? Theme.green : Theme.muted }
        Item { Layout.fillWidth: true }
        MarvinButton {
            objectName: "overviewPrimary"; visible: !!panel.state.settings && !panel.state.settings.tunnel_id
            text: overview.width < 630 ? "" : qsTranslate("Overview", "Connect ChatGPT"); glyph: "plug"; hint: qsTranslate("Overview", "Connect ChatGPT"); variant: "link"
            onClicked: shell.go("settings","",0)
        }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: overview.width < 500 ? 4 : 9
        Repeater {
            model: ["modules","tasks","approvals"]
            OverviewCounter {
                required property int index
                required property string modelData
                objectName: "overview-" + modelData
                Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 160
                tight: width < 200
                title: [qsTranslate("Overview", "Active modules"),qsTranslate("Overview", "Running tasks"),qsTranslate("Overview", "Awaiting approval")][index]
                symbol: ["cube","pulse","shield-check"][index]
                count: index === 0 ? (panel.state.modules ? shell.activeModules : -1) :
                       index === 1 ? panel.state.counts?.active ?? -1 : panel.state.action_center?.pending ?? -1
                statusText: count < 0 ? qsTranslate("Overview", "No data") : index === 0 ? qsTranslate("Overview", "Of ") + shell.modules.length :
                            index === 1 ? (count ? qsTranslate("Overview", "In progress") : qsTranslate("Overview", "Free")) : (count ? qsTranslate("Overview", "Decision required") : qsTranslate("Overview", "No requests"))
                accent: index === 2 ? Theme.amber : Theme.blue
                highlighted: index > 0 && count > 0
                onClicked: index === 2 ? overview.openDot(0,true) : shell.go(modelData,"",1)
            }
        }
    }
    AssistantSurface { Layout.fillWidth: true }
    GridLayout {
        Layout.fillWidth: true; columns: overview.width >= 760 ? 2 : 1
        uniformCellWidths: true; columnSpacing: 12; rowSpacing: 10
        Card {
            objectName: "overviewDisks"
            Layout.fillWidth: true; Layout.fillHeight: true; pad: 14; spacing: 8
            RowLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: qsTranslate("Overview", "PC status"); strong: true; size: 18 }
                MarvinButton { variant: "link"; glyph: "caret-right"; hint: qsTranslate("Overview", "Open System"); onClicked: shell.go("modules","system") }
            }
            HardwareReadings { Layout.fillWidth: true; hardware: panel.hardware }
            StatusLabel {
                Layout.fillWidth: true; glyph: "clock"
                label: panel.hardware.measuredAt ? (panel.hardware.sampleStale ? qsTranslate("Overview", "Last measurement ") : qsTranslate("Overview", "Load measured ")) + Theme.observationTime(panel.hardware.measuredAt*1000) : qsTranslate("Overview", "Measurement time unknown")
            }
            Disclosure {
                visible: !!panel.state.system_snapshot?.completed_at; Layout.fillWidth: true
                title: qsTranslate("Overview", "Saved diagnostics")
                Pair { Layout.fillWidth: true; label: qsTranslate("Overview", "Check"); value: Theme.job("system_diagnostics",panel.state.system_snapshot?.category) }
                Pair { Layout.fillWidth: true; label: qsTranslate("Overview", "Snapshot received"); value: Theme.observationTime(panel.state.system_snapshot?.completed_at) }
            }
            Repeater {
                model: (overview.initiative.history || []).filter(e => e.category === "system" && ["waiting","delivered"].includes(e.state) && e.priority > 0 && e.expires > shell.eventClock/1000).slice(0,2)
                StatusLabel { required property var modelData; Layout.fillWidth: true; glyph: "warning"; ink: Theme.amber; label: qsTranslate("Overview", "System warning, ") + Theme.observationTime(modelData.observed*1000) }
            }
        }
        Card {
            objectName: "overviewDotCard"
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: 14; spacing: 8
            AbstractButton {
                id: dotHeading
                objectName: "overviewDotHeading"
                Layout.fillWidth: true
                Layout.leftMargin: -5; Layout.rightMargin: -5
                implicitHeight: 38
                horizontalPadding: 5; verticalPadding: 3
                text: qsTranslate("Overview", "Dot activity")
                Accessible.name: qsTranslate("Overview", "Dot activity. Open suggestions and findings")
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                onClicked: overview.openDot(0,false)
                Keys.onReturnPressed: click()
                Keys.onEnterPressed: click()
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                ToolTip.visible: hovered && !pressed
                ToolTip.delay: 550
                ToolTip.text: qsTranslate("Overview", "Dot suggestions and findings")
                background: Rectangle {
                    radius: 7
                    color: dotHeading.down ? Theme.pressed : dotHeading.hovered ? Theme.hover : "transparent"
                    border.color: dotHeading.visualFocus ? Theme.blue : "transparent"
                    Behavior on color { ColorAnimation { duration: Theme.motion(dotHeading) } }
                }
                contentItem: RowLayout {
                    Txt { Layout.fillWidth: true; text: dotHeading.text; size: 18; strong: true }
                    Rectangle {
                        implicitWidth: 29; implicitHeight: 29; radius: width/2
                        color: dotHeading.hovered || dotHeading.visualFocus ? Theme.selected : Theme.raised
                        Glyph { anchors.centerIn: parent; width: 17; height: 17; symbol: "caret-right"; color: Theme.blue }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Item { id: companionSlot; objectName: "overviewDotBerth"; Layout.preferredWidth: 62; Layout.preferredHeight: 62 }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 2
                    RowLayout {
                        spacing: 8
                        Txt { strong: true; size: 19; text: "Dot" }
                        Badge {
                            text: ({off:qsTranslate("Overview", "Replies only"), important:qsTranslate("Overview", "Important notifications"), active:qsTranslate("Overview", "Active mode"), companion:qsTranslate("Overview", "Extended initiative")})[overview.initiative.policy?.level] || qsTranslate("Overview", "Unknown mode")
                            ink: Theme.blue
                        }
                    }
                    StatusLabel { Layout.fillWidth: true; glyph: shell.dotActivity === "error" ? "warning" : "pulse"; ink: shell.dotActivity === "error" ? Theme.amber : Theme.muted
                        label: overview.working ? overview.working.title + " · " + View.elapsed(shell.eventClock/1000-overview.working.since) : ({disabled:qsTranslate("Overview", "Dot off"),error:qsTranslate("Overview", "Dot unavailable"),pending:qsTranslate("Overview", "Sending request"),running:qsTranslate("Overview", "In progress"),unread:qsTranslate("Overview", "New briefing"),sent:qsTranslate("Overview", "Awaiting reply"),answered:qsTranslate("Overview", "Response received"),waiting:qsTranslate("Overview", "Awaiting briefing"),idle:qsTranslate("Overview", "Ready")})[shell.dotActivity] || qsTranslate("Overview", "No data") }
                }
            }
            GridLayout {
                Layout.fillWidth: true; columns: width < 255 ? 1 : 3
                uniformCellWidths: true; rowSpacing: 4; columnSpacing: 5
                Repeater {
                    model: [{label:qsTranslate("Overview", "Studies per day"),icon:"magnifying-glass",value:overview.stats.research},
                            {label:qsTranslate("Overview", "New findings"),icon:"flag",value:overview.stats.new_findings},
                            {label:qsTranslate("Overview", "Deferred"),icon:"archive",value:overview.stats.deferred_findings}]
                    Rectangle {
                        id: counter
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredWidth: 105; Layout.fillHeight: true
                        implicitHeight: metric.implicitHeight+12; radius: 7; color: Theme.raised
                        ColumnLayout {
                            id: metric; anchors.fill: parent; anchors.margins: 6; spacing: 1
                            RowLayout {
                                Glyph { symbol:counter.modelData.icon; color:Theme.blue; Layout.preferredWidth:17; Layout.preferredHeight:17 }
                                Txt { objectName:"metricValue-"+counter.modelData.icon; size:26; strong:true; text:String(counter.modelData.value ?? "—") }
                            }
                            Txt { Layout.fillWidth:true; size:13; color:Theme.muted; text:counter.modelData.label }
                        }
                    }
                }
            }
            Txt { visible:overview.reports.length>0; text:qsTranslate("Overview", "Latest activity"); size:15; strong:true }
            Repeater {
                model:overview.reports
                DotActivityReport {
                    Layout.fillWidth: true
                    onClicked: {
                        if (modelData.message) panel.messageDetails(modelData.message)
                        else if (modelData.discovery) panel.openDiscovery(modelData.discovery)
                        else if (modelData.briefing) {
                            shell.go("briefing")
                            shell.selectedBriefing = modelData.briefing
                            panel.dotAction("read",modelData.briefing,{})
                        }
                    }
                }
            }
            Txt { visible:overview.reports.length===0; Layout.fillWidth:true; text:qsTranslate("Overview", "No reports or findings yet"); color:Theme.muted; size:14 }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            InitiativeConnection {
                Layout.fillWidth: true; compact: true
                onOpenSettings: overview.openDot(2, false)
            }

        }
    }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 3
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: qsTranslate("Overview", "Latest activity"); strong: true; size: 18 }
            MarvinButton { text: qsTranslate("Overview", "History"); variant: "link"; onClicked: shell.go("history") }
        }
        Repeater { model: overview.activity
            ActivityRow { required property var modelData; Layout.fillWidth: true; entry: modelData
                onPicked: { if (entry.audit) shell.inspect(entry.audit); else if (entry.discovery) panel.openDiscovery(entry.discovery); else if (entry.message) panel.messageDetails(entry.message); else overview.openDot(1,false) } }
        }
        Txt { visible: !overview.activity.length; text: qsTranslate("Overview", "No events yet"); color: Theme.muted }
    }
}
