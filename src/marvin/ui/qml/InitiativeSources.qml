pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    required property var snapshot
    readonly property var policy: snapshot.policy || ({})
    property var changes: ({})
    property string stateText: ""
    property bool saving: false
    property string expanded: ""
    readonly property bool dirty: Object.keys(changes).length > 0
    readonly property var picked: changes.sources ?? policy.sources ?? []
    readonly property var groups: [
        ["resources",qsTranslate("InitiativeSources", "Resources and processes"),"stack"],
        ["storage",qsTranslate("InitiativeSources", "Storage and files"),"folder"],
        ["network",qsTranslate("InitiativeSources", "Network"),"initiative-network"],
        ["edgpt","EDGPT","chat-text"],
        ["core",qsTranslate("InitiativeSources", "Core and updates"),"download-simple"],
        ["desktop",qsTranslate("InitiativeSources", "Desktop"),"desktop"],
        ["codex",qsTranslate("InitiativeSources", "Codex results"),"cube"]
    ]
    readonly property var rights: ({
        system_inventory:qsTranslate("InitiativeSources", "Windows diagnostics"), system_app_inventory:qsTranslate("InitiativeSources", "processes"),
        system_event_metadata:qsTranslate("InitiativeSources", "Windows log"), system_file_metadata:qsTranslate("InitiativeSources", "file metadata"),
        system_network:qsTranslate("InitiativeSources", "network"), edgpt_game:qsTranslate("InitiativeSources", "game data"), edgpt_read:qsTranslate("InitiativeSources", "source status"), read:qsTranslate("InitiativeSources", "Core status"),
        operations:qsTranslate("InitiativeSources", "operations"), desktop_metadata:qsTranslate("InitiativeSources", "window metadata"), codex_observations:qsTranslate("InitiativeSources", "Codex events")
    })
    spacing: 11
    function edit(field, value) {
        const next = Object.assign({}, changes)
        if (JSON.stringify(value) === JSON.stringify(policy[field])) delete next[field]
        else next[field] = value
        changes = next
        stateText = ""
    }
    function blocked(key) {
        const missing = snapshot.blocked?.[key] || []
        if (!picked.includes(key) || !missing.length) return ""
        if (key === "network" && missing.includes("system_network")) return qsTranslate("InitiativeSources", "Network access blocked")
        return qsTranslate("InitiativeSources", "No access · ") + missing.map(g => rights[g]).join(", ")
    }
    function hour(key) { return String(changes[key] ?? policy[key] ?? 0).padStart(2,"0") + ":00" }
    Connections {
        target: panel
        function onDotLoaded(action) {
            if (action !== "initiative_settings" || !editor.saving) return
            editor.saving = false
            const saved = Object.keys(editor.changes).every(k =>
                JSON.stringify(editor.policy[k]) === JSON.stringify(editor.changes[k]))
            if (saved) editor.changes = ({})
            editor.stateText = saved ? qsTranslate("InitiativeSources", "Settings saved") : qsTranslate("InitiativeSources", "Changes unconfirmed")
        }
        function onInitiativeSaveFailed() {
            if (editor.saving) editor.stateText = qsTranslate("InitiativeSources", "Save failed. Try again.")
            editor.saving = false
        }
    }
    component Line: Rectangle {
        Layout.fillWidth: true; implicitHeight: 1; color: Theme.border
    }
    component Icon: Glyph {
        Layout.preferredWidth: 23; Layout.preferredHeight: 23
        color: Theme.text
    }
    component Heading: Txt {
        Layout.fillWidth: true; size: 21; strong: true
    }
    Heading { text: qsTranslate("InitiativeSources", "Sources") }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 0
        enabled: !editor.saving
        Repeater {
            model: editor.groups
            ColumnLayout {
                id: group
                required property int index
                required property var modelData
                readonly property string key: modelData[0]
                Layout.fillWidth: true; spacing: 0
                Line { visible: group.index > 0 }
                RowLayout {
                    Layout.fillWidth: true; spacing: 14
                    Layout.topMargin: 3; Layout.bottomMargin: 3
                    Icon { symbol: group.modelData[2] }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 1
                        Txt { Layout.fillWidth: true; text: group.modelData[1]; size: 17 }
                        Txt {
                            objectName: "initiative-blocked-" + group.key
                            Layout.fillWidth: true; visible: !!text; size: 14
                            color: editor.blocked(group.key) ? Theme.amber : Theme.muted
                            text: editor.blocked(group.key) || (group.key === "desktop" ? qsTranslate("InitiativeSources", "Investigation context only") : "")
                        }
                    }
                    Switcher {
                        objectName: "initiative-source-" + group.key
                        label: group.modelData[1]; large: true
                        checked: editor.picked.includes(group.key)
                        onClicked: editor.edit("sources", editor.picked.includes(group.key)
                            ? editor.picked.filter(k => k !== group.key) : editor.picked.concat(group.key))
                    }
                }
            }
        }
    }
    Heading { text: qsTranslate("InitiativeSources", "Initiative budget"); Layout.topMargin: 5 }
    Card {
        Layout.fillWidth: true; pad: 14; spacing: 8
        enabled: !editor.saving
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "initiative-bell" }
            Txt { Layout.fillWidth: true; text: qsTranslate("InitiativeSources", "New events per 24 hours"); size: 16 }
            InitiativeNumber {
                objectName: "initiative-field-per_day"
                label: qsTranslate("InitiativeSources", "New events per 24 hours"); format: "number"; from: 1; to: 100
                Layout.preferredWidth: 106
                value: editor.changes.per_day ?? editor.policy.per_day ?? 8
                onValueModified: editor.edit("per_day", value)
            }
        }
        Line {}
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "clock" }
            Txt { Layout.fillWidth: true; text: qsTranslate("InitiativeSources", "Interval"); size: 16 }
            MarvinButton {
                objectName: "initiativeInterval"
                glyph: "caret-down"; text: duration.displayText
                Layout.preferredWidth: Math.min(174, editor.width * .48)
                selected: editor.expanded === "interval"
                onClicked: editor.expanded = selected ? "" : "interval"
            }
        }
        InitiativeNumber {
            id: duration
            visible: editor.expanded === "interval"
            objectName: "initiative-field-interval"
            Layout.alignment: Qt.AlignRight
            label: qsTranslate("InitiativeSources", "Interval"); format: "duration"; from: 1; to: 86400
            value: editor.changes.interval ?? editor.policy.interval ?? 300
            onValueModified: editor.edit("interval", value)
        }
        Line {}
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Icon { symbol: "initiative-moon" }
            Txt { Layout.fillWidth: true; text: qsTranslate("InitiativeSources", "Quiet hours"); size: 16 }
            MarvinButton {
                objectName: "initiativeQuiet"
                glyph: "caret-down"
                text: editor.hour("quiet_start") + "–" + editor.hour("quiet_end")
                Layout.preferredWidth: Math.min(174, editor.width * .48)
                selected: editor.expanded === "quiet"
                onClicked: editor.expanded = selected ? "" : "quiet"
            }
        }
        Flow {
            visible: editor.expanded === "quiet"
            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 8
            Repeater {
                model: ["quiet_start","quiet_end"]
                InitiativeNumber {
                    required property string modelData
                    objectName: "initiative-field-" + modelData
                    label: modelData === "quiet_start" ? qsTranslate("InitiativeSources", "From") : qsTranslate("InitiativeSources", "Up to")
                    format: "clock"; from: 0; to: 23
                    value: editor.changes[modelData] ?? editor.policy[modelData] ?? 0
                    onValueModified: editor.edit(modelData, value)
                }
            }
        }
        Txt {
            visible: editor.expanded === "quiet"; Layout.fillWidth: true; size: 14
            text: qsTranslate("InitiativeSources", "Local PC time. Set both times equal to disable quiet hours.")
            color: Theme.muted
        }
    }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 12
        MarvinButton {
            objectName: "initiativeSave"
            implicitWidth: 216; implicitHeight: 43; typeSize: 17
            text: editor.saving ? qsTranslate("InitiativeSources", "Saving…") : qsTranslate("InitiativeSources", "Save")
            glyph: "initiative-save"; enabled: editor.dirty && !editor.saving && !panel.dotReadFailed
            onClicked: {
                editor.saving = true
                panel.dotAction("initiative_settings", "", editor.changes)
            }
        }
        Txt {
            height: 43; visible: editor.snapshot.used != null; size: 15
            readonly property bool exhausted: editor.snapshot.used >= editor.policy.per_day
            color: exhausted ? Theme.amber : Theme.muted
            text: (exhausted ? qsTranslate("InitiativeSources", "Budget exhausted · ") : qsTranslate("InitiativeSources", "Used · ")) + editor.snapshot.used + qsTranslate("InitiativeSources", " of ") + editor.policy.per_day
        }
    }
    Txt {
        Layout.fillWidth: true; visible: !!text; size: 15
        text: panel.dotReadFailed ? qsTranslate("InitiativeSources", "Data out of date. Wait for reconnection.") : editor.stateText
        color: editor.dirty || panel.dotReadFailed ? Theme.amber : Theme.green
    }
}
