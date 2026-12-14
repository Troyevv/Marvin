import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: sources
    objectName: "section-collection"
    required property var module
    required property var stats
    readonly property bool on: !!module.collecting
    readonly property bool wide: width >= 980
    readonly property color ink: Theme.moduleStyle("edgpt").ink
    readonly property string fault: module.error || stats.error || ""
    readonly property bool inventoried: stats.inventory_ready === true
    readonly property bool hasTotal: inventoried && !stats.directory_error && stats.total > 0
    readonly property bool current: on && !fault
    readonly property var events: stats.recent_events || []
    readonly property double newest: events.length ? events[0].seq : 0
    property double previous: 0
    onNewestChanged: {
        if (previous > 0 && newest > previous && sources.current && Theme.motion(sources))
            received.restart();
        previous = newest;
    }
    readonly property var snapshots: stats.sidecars || []
    readonly property var damage: stats.last_damage
    readonly property string mode: fault && module.state !== "stopped" ? qsTranslate("EdSources", "Read error") :
        !on ? qsTranslate("EdSources", "Stopped") : !inventoried ? qsTranslate("EdSources", "Finding Journals") : !stats.scan_time ? qsTranslate("EdSources", "Importing history") :
        stats.done < stats.total ? qsTranslate("EdSources", "Reading Journals") : qsTranslate("EdSources", "Observation")
    readonly property color modeInk: fault && module.state !== "stopped" ? Theme.danger : !on ? Theme.muted :
        stats.complete && stats.done === stats.total ? Theme.green : ink
    spacing: 14

    function number(value, decimals = 0) {
        return value == null ? "—" : Number(value).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", decimals);
    }
    function stamp(value) {
        if (!value) return "—";
        const dt = new Date(value);
        return isNaN(dt.getTime()) ? value : Theme.observationTime(value);
    }
    function snapshotLabel(s) {
        if (!on && s.status === "ok") return qsTranslate("EdSources", "Last known");
        if (s.status === "missing") return s.latest != null ? qsTranslate("EdSources", "Previously saved") : qsTranslate("EdSources", "File missing");
        if (s.status === "ok") return qsTranslate("EdSources", "Read");
        return qsTranslate("EdSources", "Read error");
    }
    component Stat: ColumnLayout {
        required property string label
        required property string value
        property string unit: ""
        Layout.fillWidth: true
        spacing: 1
        Txt { text: parent.label; size: 14; color: Theme.muted; Layout.fillWidth: true }
        RowLayout {
            spacing: 5
            Txt { text: parent.parent.value; size: 38; strong: true; font.letterSpacing: -1 }
            Txt { text: parent.parent.unit; size: 15; color: Theme.muted; visible: !!text }
        }
    }
    component Divider: Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    component InfoLine: RowLayout {
        id: line
        required property string label
        required property string value
        property color valueInk: Theme.text
        Layout.fillWidth: true
        Txt { text: line.label; size: 14; color: Theme.muted; Layout.fillWidth: true }
        Txt { text: line.value; size: 14; strong: true; color: line.valueInk; Layout.maximumWidth: line.width * 0.6 }
    }
    component FeedLine: RowLayout {
        id: row
        property var entry: ({})
        property bool heading: false
        property bool latest: false
        Layout.fillWidth: true
        spacing: 12
        Rectangle {
            implicitWidth: 6; implicitHeight: 6; radius: 3
            color: row.latest ? sources.ink : "transparent"
            border.width: row.heading ? 0 : 1
            border.color: row.latest ? sources.ink : Theme.border
        }
        Txt {
            Layout.fillWidth: true
            Layout.preferredWidth: 155
            text: row.heading ? qsTranslate("EdSources", "Event") : row.entry.event
            strong: !row.heading; size: row.heading ? 13 : 15
            color: row.heading ? Theme.muted : Theme.text
        }
        Txt {
            Layout.fillWidth: true; Layout.preferredWidth: 128
            text: row.heading ? qsTranslate("EdSources", "Game time") : sources.stamp(row.entry.source_time)
            size: row.heading ? 13 : 14; color: Theme.muted
        }
        Txt {
            Layout.fillWidth: true; Layout.preferredWidth: 92
            text: row.heading ? qsTranslate("EdSources", "Received") : sources.stamp(row.entry.observed_at)
            size: row.heading ? 13 : 14; color: row.heading ? Theme.muted : Theme.text
        }
        Txt {
            visible: row.width > 625
            Layout.fillWidth: true; Layout.preferredWidth: 230
            text: row.heading ? qsTranslate("EdSources", "Journal") : row.entry.filename
            size: row.heading ? 13 : 14; color: Theme.muted
            elide: Text.ElideMiddle; maximumLineCount: 1
            ToolTip.visible: fileHover.hovered && truncated
            ToolTip.text: text
            HoverHandler { id: fileHover }
        }
    }

    GridLayout {
        Layout.fillWidth: true
        columns: sources.wide ? 2 : 1; rowSpacing: 14; columnSpacing: 14
        Card {
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.preferredWidth: 650
            pad: 20; spacing: 13
            color: Qt.tint(Theme.surface, Qt.rgba(sources.ink.r, sources.ink.g, sources.ink.b, .035))
            RowLayout {
                Layout.fillWidth: true
                SectionTitle { Layout.fillWidth: true; title: qsTranslate("EdSources", "Journal collector"); glyph: "edgpt-emblem"; ink: sources.ink }
                Badge { text: sources.mode; ink: sources.modeInk }
            }
            GridLayout {
                Layout.fillWidth: true
                columns: width < 410 ? 2 : 3
                uniformCellWidths: true; columnSpacing: 12
                Stat { label: qsTranslate("EdSources", "Stored events"); value: sources.number(stats.records) }
                Stat { label: qsTranslate("EdSources", "Files in folder"); value: sources.number(sources.inventoried && !stats.directory_error ? stats.total : null) }
                Stat {
                    label: qsTranslate("EdSources", "Storage including WAL")
                    value: sources.number(stats.storage_bytes == null ? null : stats.storage_bytes / (large ? 1073741824 : 1048576), 1)
                    readonly property bool large: stats.storage_bytes >= 1073741824
                    unit: stats.storage_bytes == null ? "" : large ? qsTranslate("EdSources", "GiB") : qsTranslate("EdSources", "MiB")
                }
            }
            Divider {}
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    text: !sources.on ? qsTranslate("EdSources", "Collection stopped") : stats.directory_error ? qsTranslate("EdSources", "Folder unavailable") :
                        !sources.inventoried ? qsTranslate("EdSources", "Finding files") : stats.total === 0 ? qsTranslate("EdSources", "No Journals in folder yet") :
                        stats.complete && stats.done === stats.total ? qsTranslate("EdSources", "Files verified") : qsTranslate("EdSources", "Files read")
                    size: 14; Layout.fillWidth: true
                }
                Txt {
                    objectName: "edFileProgress"
                    text: sources.hasTotal ? sources.number(stats.done) + " / " + sources.number(stats.total) : "—"
                    size: 15; strong: true
                }
                Txt {
                    visible: sources.hasTotal
                    text: visible ? Math.floor(100 * stats.done / stats.total) + " %" : ""
                    color: sources.ink; size: 14
                }
            }
            Bar {
                Layout.fillWidth: true; visible: sources.hasTotal
                ink: sources.on ? sources.ink : Theme.muted
                value: sources.hasTotal ? 100 * stats.done / stats.total : 0
            }
        }
        IngestRate {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 400
            samples: stats.activity || []; measuring: sources.current
        }
    }
    Card {
        Layout.fillWidth: true; pad: 12
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Glyph { symbol: "folder-open"; color: sources.ink }
            Txt { text: qsTranslate("EdSources", "Journal folder"); strong: true; visible: sources.width > 790 }
            Txt {
                Layout.fillWidth: true; text: sources.module.source_directory || qsTranslate("EdSources", "Folder not set")
                elide: Text.ElideMiddle; maximumLineCount: 1; color: Theme.muted
                ToolTip.visible: folderHover.hovered && truncated
                ToolTip.text: text
                HoverHandler { id: folderHover }
            }
            MarvinButton {
                text: qsTranslate("EdSources", "Choose folder"); glyph: "folder-open"; enabled: sources.on && !panel.action
                onClicked: panel.chooseJournal()
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: sources.wide ? 2 : 1; rowSpacing: 14; columnSpacing: 14
        Card {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 650
            spacing: 12
            SectionTitle { title: qsTranslate("EdSources", "Recent events"); subtitle: qsTranslate("EdSources", "In profile database insertion order"); glyph: "list-checks"; ink: sources.ink }
            FeedLine { heading: true }
            Divider {
                Rectangle {
                    id: receipt
                    anchors.fill: parent
                    color: sources.ink; opacity: 0
                    NumberAnimation on opacity {
                        id: received
                        running: false
                        from: 0.8; to: 0; duration: Theme.motion(sources, true)
                        easing.type: Theme.easing
                    }
                }
            }
            Repeater {
                model: sources.events
                FeedLine { required property var modelData; required property int index; entry: modelData; latest: index === 0 }
            }
            Txt { visible: !sources.events.length; text: qsTranslate("EdSources", "No confirmed events yet"); color: Theme.muted; Layout.fillWidth: true }
            Item { Layout.fillHeight: true }
        }
        Card {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 400
            spacing: 8
            SectionTitle { title: qsTranslate("EdSources", "Diagnostics"); glyph: "pulse"; ink: sources.ink }
            InfoLine { label: qsTranslate("EdSources", "Last verification"); value: sources.stamp(stats.scan_time) }
            InfoLine { label: qsTranslate("EdSources", "Files with partial lines"); value: sources.number(stats.pending) }
            InfoLine { label: qsTranslate("EdSources", "Damaged records"); value: sources.number(stats.damaged); valueInk: stats.damaged > 0 ? Theme.amber : Theme.text }
            InfoLine { visible: !!stats.last_gap; label: qsTranslate("EdSources", "Observation gap"); value: sources.stamp(stats.last_gap?.last_poll) + " — " + sources.stamp(stats.last_gap?.resumed) }
            Divider { visible: !!sources.fault || !!sources.damage }
            Txt { visible: !!sources.fault; text: sources.fault; color: Theme.danger; Layout.fillWidth: true; size: 14 }
            Txt {
                visible: !!sources.damage
                text: sources.damage ? sources.damage.filename + qsTranslate("EdSources", " · bytes ") + sources.damage.position : ""
                color: Theme.amber; size: 14; strong: true; Layout.fillWidth: true
            }
            Txt {
                visible: !!sources.damage; text: sources.damage?.error || ""
                size: 13; color: Theme.muted; Layout.fillWidth: true
            }
            Item { Layout.fillHeight: true }
        }
    }
    Card {
        Layout.fillWidth: true
        SectionTitle { title: qsTranslate("EdSources", "Snapshot files"); subtitle: qsTranslate("EdSources", "Source and last observation times"); glyph: "stack"; ink: sources.ink }
        ProviderTable {
            Layout.fillWidth: true
            columns: [qsTranslate("EdSources", "File"), qsTranslate("EdSources", "Game time"), qsTranslate("EdSources", "Observation"), qsTranslate("EdSources", "Status")]
            weights: [1, 1, 1, 1.4]
            rows: sources.snapshots.map(s => [s.name, sources.stamp(s.source_time), sources.stamp(s.observed_at),
                {text:sources.snapshotLabel(s), detail:["ok","missing"].includes(s.status) ? "" : s.status}])
            emptyText: qsTranslate("EdSources", "Collector has not checked snapshots yet")
        }
    }
}
