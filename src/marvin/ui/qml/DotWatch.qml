import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property var prefs: controller.p
    readonly property var sources: snapshot.sources || ({})
    readonly property var entries: snapshot.events || []
    readonly property string monitorState: panel.dotReadFailed ? "unavailable" : snapshot.local_monitor?.state || "waiting"
    readonly property bool observing: !!prefs.monitoring && ["observing", "partial"].includes(monitorState)
    readonly property bool sourceError: sources.system === "degraded" || ["unavailable", "degraded"].includes(sources.edgpt)
    readonly property var lastMemory: entries.find(event => event.kind === "memory" && event.freshness === "fresh")
    readonly property bool aboveThreshold: sources.system === "running" && !!lastMemory && lastMemory.value >= prefs.rule?.threshold
    spacing: 16
    DotActivity {
        Layout.fillWidth: true
        snapshot: page.snapshot
        controller: page.controller
    }
    DotHeader {
        Layout.fillWidth: true
        icon: "pulse"
        kicker: qsTranslate("DotWatch", "Local monitoring")
        title: panel.dotReadFailed ? qsTranslate("DotWatch", "Collector disconnected") :
               page.prefs.monitoring === false ? qsTranslate("DotWatch", "Monitoring paused") : page.observing ?
                   (page.aboveThreshold ? qsTranslate("DotWatch", "Memory threshold exceeded") : page.monitorState === "partial" ? qsTranslate("DotWatch", "Some sources unavailable") : page.sourceError ? qsTranslate("DotWatch", "Source needs attention") : qsTranslate("DotWatch", "Monitoring active")) :
                   ({ stopped: qsTranslate("DotWatch", "Collector stopped"), delayed: qsTranslate("DotWatch", "New reading delayed"), unavailable: qsTranslate("DotWatch", "Measurement error"),
                      no_source: qsTranslate("DotWatch", "No available sources") })[page.monitorState] || qsTranslate("DotWatch", "Waiting for observation")
        detail: page.snapshot.local_monitor?.last_sample_at ?
                    qsTranslate("DotWatch", "Last local observation · ") + Categories.stamp(page.snapshot.local_monitor.last_sample_at * 1000) :
                    qsTranslate("DotWatch", "This device checks the memory rule and game Journal status.")
        ink: page.observing && page.aboveThreshold ? Theme.danger : page.sourceError && page.prefs.monitoring ? Theme.amber : Theme.blue
        Switcher {
            checked: !!page.prefs.monitoring
            label: qsTranslate("DotWatch", "Local monitoring")
            onClicked: page.controller.save("monitoring", !page.prefs.monitoring)
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        DotMemory {
            Layout.fillWidth: true
            Layout.preferredWidth: 760
            Layout.fillHeight: true
            events: page.entries
            threshold: page.prefs.rule?.threshold
            source: page.sources.system || ""
            observing: page.observing && page.sources.system === "running"
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 520
            Layout.fillHeight: true
            Txt {
                text: qsTranslate("DotWatch", "Sources")
                strong: true
                size: 20
            }
            Repeater {
                model: ["system", "edgpt"]
                RowLayout {
                    required property string modelData
                    readonly property string stateCode: page.sources[modelData] || "unknown"
                    readonly property bool bad: ["unavailable", "degraded"].includes(stateCode)
                    Layout.fillWidth: true
                    spacing: 12
                    Glyph {
                        symbol: modelData === "system" ? "memory" : "planet"
                        color: bad ? Theme.amber : Theme.blue
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Txt {
                            text: Categories.labels()[modelData]
                            strong: true
                        }
                        Txt {
                            Layout.fillWidth: true
                            size: 14
                            color: bad ? Theme.amber : Theme.muted
                            text: ({
                                    running: qsTranslate("DotWatch", "Memory counter available"),
                                    available: qsTranslate("DotWatch", "Game Journal available"),
                                    unavailable: qsTranslate("DotWatch", "Journal unavailable"),
                                    unknown: qsTranslate("DotWatch", "Waiting for observation"),
                                    degraded: qsTranslate("DotWatch", "Source error"),
                                    stopped: qsTranslate("DotWatch", "Source off")
                                })[stateCode] || qsTranslate("DotWatch", "No information")
                        }
                    }
                    Glyph {
                        symbol: bad ? "warning" : ["available", "running"].includes(stateCode) ? "check-circle" : "clock"
                        color: bad ? Theme.amber : Theme.muted
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            SettingRow {
                Layout.fillWidth: true
                title: qsTranslate("DotWatch", "Notification display")
                description: page.snapshot.last_displayed ? Categories.stamp(page.snapshot.last_displayed) : qsTranslate("DotWatch", "No display confirmations yet")
                MarvinButton {
                    text: qsTranslate("DotWatch", "History")
                    variant: "link"
                    onClicked: shell.go("history")
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 760
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "clock-counter-clockwise"
                    color: Theme.blue
                }
                Txt {
                    text: qsTranslate("DotWatch", "Observation log")
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                text: qsTranslate("DotWatch", "No new events yet.")
                visible: !page.entries.length
                color: Theme.muted
            }
            Repeater {
                model: page.entries
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 7
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Glyph {
                            symbol: modelData.severity === "critical" ? "warning" : Categories.icons[modelData.category]
                            color: modelData.severity === "critical" ? Theme.danger : Theme.blue
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3
                            Txt {
                                text: modelData.summary
                                strong: true
                                Layout.fillWidth: true
                            }
                            Flow {
                                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
                                Badge { visible: modelData.severity === "critical"; text: qsTranslate("DotWatch", "Critical"); ink: Theme.danger }
                                Badge { text: Categories.freshness()[modelData.freshness] || qsTranslate("DotWatch", "Time unknown"); ink: modelData.freshness === "stale" ? Theme.amber : Theme.muted }
                                Txt { height: 25; text: Categories.stamp(modelData.observed_at); color: Theme.muted; size: 13 }
                            }
                            Disclosure {
                                Layout.fillWidth: true; title: qsTranslate("DotWatch", "Source")
                                Pair { Layout.fillWidth: true; label: qsTranslate("DotWatch", "Source"); value: modelData.source }
                                Pair { Layout.fillWidth: true; label: qsTranslate("DotWatch", "ID"); value: modelData.event_id }
                            }
                        }
                    }
                }
            }
            MarvinButton {
                text: qsTranslate("DotWatch", "Create test event")
                glyph: "flag"
                enabled: !!page.prefs.monitoring
                onClicked: panel.dotAction("test", "", {})
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 520
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "gauge"
                    color: Theme.blue
                }
                Txt {
                    text: qsTranslate("DotWatch", "Memory rule")
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                text: qsTranslate("DotWatch", "A warning appears if usage stays above the threshold.")
                color: Theme.muted
                Layout.fillWidth: true
            }
            Repeater {
                model: [["threshold", qsTranslate("DotWatch", "Usage threshold, %"), 1, 100], ["hysteresis", qsTranslate("DotWatch", "Reset drop, percentage points"), 1, 50], ["duration", qsTranslate("DotWatch", "Time above threshold, s"), 0, 3600], ["cooldown", qsTranslate("DotWatch", "Alert cooldown, s"), 30, 86400]]
                SettingRow {
                    required property var modelData
                    Layout.fillWidth: true
                    title: modelData[1]
                    DotNumber {
                        label: modelData[1]
                        from: modelData[2]
                        to: modelData[3]
                        value: page.prefs.rule?.[modelData[0]] ?? from
                        onValueModified: {
                            const rule = Object.assign({}, page.prefs.rule);
                            rule[modelData[0]] = value;
                            page.controller.save("rule", rule);
                        }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            Txt {
                text: qsTranslate("DotWatch", "Quiet hours")
                strong: true
                size: 18
            }
            Txt {
                text: qsTranslate("DotWatch", "Local time. Set both times equal to disable.")
                color: Theme.muted
                Layout.fillWidth: true
            }
            RowLayout {
                Txt {
                    text: qsTranslate("DotWatch", "From")
                }
                DotNumber {
                    label: qsTranslate("DotWatch", "Quiet hours start")
                    from: 0
                    to: 23
                    value: page.prefs.quiet_start ?? 22
                    onValueModified: page.controller.save("quiet_start", value)
                }
                Txt {
                    text: qsTranslate("DotWatch", "to")
                }
                DotNumber {
                    label: qsTranslate("DotWatch", "Quiet hours end")
                    from: 0
                    to: 23
                    value: page.prefs.quiet_end ?? 7
                    onValueModified: page.controller.save("quiet_end", value)
                }
            }
        }
    }
}
