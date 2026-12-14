pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

GridLayout {
    id: form
    required property var scope
    readonly property var policy: scope.p
    readonly property bool proactive: !!policy.level && policy.level !== "off"
    readonly property bool mayResearch: ["active","companion"].includes(policy.level)
    columns: proactive && width >= 1170 ? 2 : 1
    columnSpacing: 22; rowSpacing: 16

    component Toggle: SettingRow {
        id: toggle
        required property string setting
        Layout.fillWidth: true; titleSize: 18; descriptionSize: 15
        Switcher {
            objectName: "initiative-toggle-" + toggle.setting
            large: true; label: toggle.title
            checked: !!form.policy[toggle.setting]
            onClicked: form.scope.save(toggle.setting, !form.policy[toggle.setting])
        }
    }
    component CategorySet: ColumnLayout {
        id: categories
        required property string setting
        required property string title
        Layout.fillWidth: true
        spacing: 8
        Txt { text: categories.title; size: 16; color: Theme.muted; Layout.fillWidth: true }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
            Repeater {
                model: Object.keys(form.scope.labels)
                MarvinButton {
                    required property string modelData
                    text: form.scope.labels[modelData]
                    selected: (form.policy[categories.setting] || []).includes(modelData)
                    glyph: selected ? "check" : ""
                    variant: selected ? "primary" : "normal"
                    implicitHeight: 39; typeSize: 15
                    Accessible.checkable: true; Accessible.checked: selected
                    onClicked: form.scope.flip(categories.setting, modelData)
                }
            }
        }
    }
    component Field: RowLayout {
        id: row
        required property string title
        required property string setting
        required property int minimum
        required property int maximum
        property string format: "number"
        Layout.fillWidth: true
        Txt { text: row.title; Layout.fillWidth: true; Layout.minimumWidth: 60 }
        InitiativeNumber {
            objectName: "initiative-field-" + row.setting
            label: row.title; format: row.format
            from: row.minimum; to: row.maximum
            value: form.policy[row.setting] ?? from
            onValueModified: form.scope.save(row.setting, value)
        }
    }
    InitiativeSources {
        visible: form.proactive
        Layout.fillWidth: true
        snapshot: form.scope.snapshot
        Layout.preferredWidth: Math.min(710, form.width * .42)
        Layout.alignment: Qt.AlignTop
    }
    ColumnLayout {
        id: existing
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
        Layout.preferredWidth: form.width * .58
        spacing: 16
        Card {
            Layout.fillWidth: true; pad: form.width >= 720 ? 22 : 14; spacing: 15
            SectionTitle { Layout.fillWidth: true; titleSize: 23; title: qsTranslate("InitiativeSettings", "When Dot can contact you"); glyph: "chat-text" }
            GridLayout {
                Layout.fillWidth: true; columns: width >= 1020 ? 4 : width >= 435 ? 2 : 1
                uniformCellWidths: true; rowSpacing: 10; columnSpacing: 12
                Repeater {
                    model: form.scope.modes
                    MarvinButton {
                        id: mode
                        required property var modelData
                        required property int index
                        Layout.fillWidth: true; Layout.fillHeight: true
                        implicitHeight: contentItem.implicitHeight + 28
                        padding: 14
                        objectName: "initiative-mode-" + modelData[0]
                        selected: form.policy.level === modelData[0]
                        Accessible.name: modelData[1] + ". " + modelData[2]
                        Accessible.checkable: true; Accessible.checked: selected
                        onClicked: form.scope.save("level",modelData[0])
                        background: Rectangle {
                            radius: 10
                            color: mode.selected ? Theme.selected : mode.hovered ? Theme.hover : Theme.bg
                            border.color: mode.selected || mode.visualFocus ? Theme.blue : Theme.border
                            border.width: mode.selected || mode.visualFocus ? 2 : 1
                        }
                        contentItem: ColumnLayout {
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true
                                Tile {
                                    objectName: "modeIcon-" + mode.modelData[0]
                                    glyph: ["chat-text","flag","magnifying-glass","planet"][mode.index]
                                    implicitWidth: 45; implicitHeight: 45
                                    ink: mode.selected ? Theme.blue : Theme.muted
                                }
                                Item { Layout.fillWidth: true }
                                Glyph {
                                    Layout.alignment: Qt.AlignTop
                                    symbol: mode.selected ? "check-circle" : "circle"
                                    color: mode.selected ? Theme.blue : Theme.border
                                    Layout.preferredWidth: 20; Layout.preferredHeight: 20
                                }
                            }
                            Txt { Layout.fillWidth: true; strong: true; size: 19; text: mode.modelData[1]; color: mode.selected ? Theme.blue : Theme.text }
                            Txt { Layout.fillWidth: true; Layout.fillHeight: true; verticalAlignment: Text.AlignTop; text: mode.modelData[2]; size: 15; color: Theme.muted }
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Flow {
                objectName: "initiativeSummary"
                Layout.fillWidth: true; Layout.preferredHeight: implicitHeight
                spacing: 12
                Txt { text: qsTranslate("InitiativeSettings", "Current settings"); strong: true; size: 15 }
                StatusLabel { visible: !form.proactive; glyph: "chat-text"; label: form.policy.level === "off" ? qsTranslate("InitiativeSettings", "Replies to requests only") : qsTranslate("InitiativeSettings", "Settings unavailable") }
                StatusLabel { visible: form.proactive; glyph: "flag"; label: qsTranslate("InitiativeSettings", "Topics: ") + (form.policy.categories?.length ?? "—") }
                StatusLabel { visible: form.proactive; glyph: "chat-text"; label: qsTranslate("InitiativeSettings", "New events per 24 hours: up to ") + (form.policy.per_day ?? "—") }
                StatusLabel {
                    objectName: "initiativeResearchSummary"; visible: form.mayResearch
                    glyph: "magnifying-glass"; label: form.policy.discovery ? qsTranslate("InitiativeSettings", "Research projects: ") + (form.policy.repositories?.length ?? "—") : qsTranslate("InitiativeSettings", "Research off")
                }
                StatusLabel {
                    visible: form.proactive; glyph: "codex-branch"
                    label: form.policy.delegate ? qsTranslate("InitiativeSettings", "Codex tasks per day: up to ") + (form.policy.tasks_per_day ?? "—") : qsTranslate("InitiativeSettings", "Codex off")
                }
            }
        }
        GridLayout {
            visible: form.proactive; Layout.fillWidth: true
            columns: existing.width >= 780 ? 2 : 1; uniformCellWidths: true; rowSpacing: 10; columnSpacing: 12
            Card {
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: form.width >= 720 ? 21 : 14; spacing: 13
                SectionTitle { Layout.fillWidth: true; titleSize: 21; title: qsTranslate("InitiativeSettings", "Topics and notifications"); glyph: "flag" }
                CategorySet { title: qsTranslate("InitiativeSettings", "What Dot can write about"); setting: "categories" }
                Disclosure {
                    spacious: true
                    Layout.fillWidth: true; title: qsTranslate("InitiativeSettings", "Priority topics")
                    CategorySet { title: qsTranslate("InitiativeSettings", "Events to treat as important"); setting: "priority_categories" }
                }
                Toggle { title: qsTranslate("InitiativeSettings", "Allow important notifications"); setting: "important_in_quiet" }
                Disclosure {
                    spacious: true
                    Layout.fillWidth: true; title: qsTranslate("InitiativeSettings", "Frequency and repeats")
                    Field { title: qsTranslate("InitiativeSettings", "Event stability delay"); setting: "debounce"; minimum: 0; maximum: 300; format: "duration" }
                    Field { title: qsTranslate("InitiativeSettings", "Repeat interval"); setting: "cooldown"; minimum: 1; maximum: 86400; format: "duration" }
                }
                MarvinButton {
                    text: form.policy.paused_until > Date.now()/1000 ? qsTranslate("InitiativeSettings", "Resume messages") : qsTranslate("InitiativeSettings", "Pause for an hour")
                    glyph: "clock"; variant: "ghost"
                    onClicked: form.scope.save("paused_until", form.policy.paused_until > Date.now()/1000 ? 0 : Date.now()/1000 + 3600)
                }
            }
            Card {
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: form.width >= 720 ? 21 : 14; spacing: 13
                SectionTitle { Layout.fillWidth: true; titleSize: 21; title: qsTranslate("InitiativeSettings", "Dot capabilities"); glyph: "magnifying-glass" }
                Toggle {
                    visible: form.mayResearch
                    title: qsTranslate("InitiativeSettings", "Independent research"); setting: "discovery"
                    description: qsTranslate("InitiativeSettings", "Dot selects a topic within allowed projects.")
                }
                ColumnLayout {
                    visible: form.mayResearch && !!form.policy.discovery
                    Layout.fillWidth: true; spacing: 5
                    ProjectPicker {
                        objectName: "initiativeProjects"
                        Layout.fillWidth: true
                        revision: form.scope.snapshot.github_project_revision || ""
                        allowed: form.policy.repositories || []
                        onAddProjects: projects => panel.dotAction("add_github_projects","",{revision:revision,repositories:projects})
                        onSaveProjects: projects => form.scope.save("repositories",projects)
                    }
                    Disclosure {
                        spacious: true
                        Layout.fillWidth: true; title: qsTranslate("InitiativeSettings", "Research frequency")
                        Field { title: qsTranslate("InitiativeSettings", "Studies per day"); setting: "research_per_day"; minimum: 1; maximum: 24 }
                        Field { title: qsTranslate("InitiativeSettings", "Interval"); setting: "research_interval"; minimum: 60; maximum: 86400; format: "duration" }
                    }
                }
                Rectangle { visible: form.mayResearch; Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                Toggle {
                    title: qsTranslate("InitiativeSettings", "Use Codex"); setting: "delegate"
                    description: qsTranslate("InitiativeSettings", "Dot can ask Codex to analyse a complex event.")
                }
                ColumnLayout {
                    visible: !!form.policy.delegate; Layout.fillWidth: true; spacing: 8
                    CategorySet { title: qsTranslate("InitiativeSettings", "What to share with Codex"); setting: "delegate_categories" }
                    Disclosure {
                        spacious: true
                        objectName: "initiativeCodexBudget"; Layout.fillWidth: true; title: qsTranslate("InitiativeSettings", "Codex budget and settings")
                        Field { title: qsTranslate("InitiativeSettings", "Tasks per day"); setting: "tasks_per_day"; minimum: 1; maximum: 20 }
                        Field { title: qsTranslate("InitiativeSettings", "Reserved quota, %"); setting: "reserve_percent"; minimum: 1; maximum: 99 }
                        Txt { Layout.fillWidth: true; text: qsTranslate("InitiativeSettings", "Maximum reasoning effort"); color: Theme.muted }
                        Flow {
                            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 4
                            Repeater {
                                model: [["low",qsTranslate("InitiativeSettings", "Low")],["medium",qsTranslate("InitiativeSettings", "Medium")],["high",qsTranslate("InitiativeSettings", "High")],["xhigh",qsTranslate("InitiativeSettings", "Maximum")]]
                                MarvinButton {
                                    required property var modelData
                                    text: modelData[1]; selected: form.policy.max_effort === modelData[0]
                                    glyph: selected ? "check" : ""; variant: selected ? "primary" : "normal"
                                    implicitHeight: 39; typeSize: 15
                                    Accessible.checkable: true; Accessible.checked: selected
                                    onClicked: form.scope.save("max_effort",modelData[0])
                                }
                            }
                        }
                        Entry { Layout.fillWidth: true; Accessible.name: qsTranslate("InitiativeSettings", "Codex model"); placeholderText: qsTranslate("InitiativeSettings", "Model from Codex catalogue"); text: form.policy.model || ""; onEditingFinished: form.scope.save("model",text.trim() || null) }
                        Field { title: qsTranslate("InitiativeSettings", "Task interval"); setting: "task_interval"; minimum: 1; maximum: 86400; format: "duration" }
                        Field { title: qsTranslate("InitiativeSettings", "Task deadline"); setting: "task_timeout"; minimum: 10; maximum: 900; format: "duration" }
                    }
                }
            }
        }
        Disclosure {
                    spacious: true
            objectName: "initiativeAccess"
            Layout.fillWidth: true; title: qsTranslate("InitiativeSettings", "Permissions and recipient")
            expanded: form.proactive && form.scope.sub.state === "permission_error"
            Repeater {
                model: ["dot_proactive","dot_read","dot_notify","dot_discovery","dot_delegate","codex_observations"]
                GrantRow { required property string modelData; Layout.fillWidth: true; grantName: modelData }
            }
            EventConnectionDetails { Layout.fillWidth: true; lease: form.scope.sub }
            Pair { visible: !!form.scope.sub.pending_url; Layout.fillWidth: true; label: qsTranslate("InitiativeSettings", "Recipient"); value: form.scope.sub.pending_url || "" }
            EventApprovalButton { visible: !!form.scope.sub.pending_url; text: qsTranslate("InitiativeSettings", "Allow this address"); approvalAction: "approve_initiative"; lease: form.scope.sub }
            MarvinButton { visible: !!form.scope.sub.approved; text: qsTranslate("InitiativeSettings", "Revoke subscription"); onClicked: panel.dotAction("forget_initiative","",{}) }
        }
    }
}
