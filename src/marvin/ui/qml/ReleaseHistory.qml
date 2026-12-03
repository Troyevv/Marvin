import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: journal
    objectName: "releaseHistory"
    spacing: slim ? 9 : 18
    readonly property bool slim: width < 760
    readonly property var update: panel.state.updates || ({})
    readonly property string scope: shell.moduleId === "offer" ? "offer" : "installed"
    property var selection: ({})
    function sync() {
        const next = update.historyPage?.scope === scope ? update.historyPage : ({})
        if (JSON.stringify(next) !== JSON.stringify(selection)) selection = next
    }
    Component.onCompleted: sync()
    onUpdateChanged: sync()
    readonly property var releases: selection.versions || []
    readonly property var modules: ["", ...Object.keys(selection.modules || {}).sort()]
    readonly property var entries: selection.rows || []
    property string folded: ""
    readonly property bool expanded: !!selection.version && folded !== selection.version
    function request(version, module, page, offset) {
        panel.updateAction("history", [scope,version,module,page,offset].join("|"))
    }
    function select(version) {
        if (version === selection.version) folded = expanded ? version : ""
        else { folded = ""; request(version, selection.module || "", 0, selection.offset || 0) }
    }
    function dateLabel(iso) {
        if (!iso) return ""
        const d = new Date(iso + "T12:00:00Z")
        return d.toLocaleDateString(Qt.locale("ru_RU"), "d MMMM yyyy")
    }
    function categoryInk(kind) {
        return ({important:Theme.amber, known_issue:Theme.danger, new:Theme.green,
                 improved:"#9dcdf2", fixed:"#cbb8ef"})[kind] || Theme.text
    }
    function symbol(name) {
        return ({edgpt:"edgpt-emblem", codex:"codex-branch", system:"cpu",
                 desktop:"desktop-focus", core:"package"})[name] || "cube"
    }
    function blocks(urgent) {
        const groups = []
        for (const row of entries) {
            if (!row.title || !!row.urgent !== urgent) continue
            let group = groups.find(g => g.name === row.component)
            if (!group) { group = {name:row.component, label:row.module, items:[]}; groups.push(group) }
            group.items.push(row)
        }
        return groups
    }
    component ModuleGroup: ColumnLayout {
        id: group
        required property var block
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
        spacing: 10
        RowLayout {
            spacing: 10
            DotMark { visible: group.block.name === "dot"; Layout.preferredWidth: 29; Layout.preferredHeight: 29 }
            Glyph { visible: group.block.name !== "dot"; symbol: journal.symbol(group.block.name); color: Theme.moduleStyle(group.block.name).ink; Layout.preferredWidth: 27; Layout.preferredHeight: 27 }
            Txt { text: group.block.label; strong: true; size: 20; color: Theme.moduleStyle(group.block.name).ink }
        }
        Repeater {
            model: group.block.items
            delegate: ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; Layout.bottomMargin: 7; spacing: 4
                RowLayout {
                    spacing: 7
                    Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 3; color: journal.categoryInk(modelData.kind) }
                    Txt { Layout.fillWidth: true; text: modelData.category + (modelData.flags ? "   ·   " + modelData.flags : ""); strong: true; size: 17; color: journal.categoryInk(modelData.kind) }
                }
                Txt { Layout.fillWidth: true; text: modelData.title; strong: true; size: 18 }
                Txt { objectName: "historyDetail"; Layout.fillWidth: true; text: modelData.detail; size: 18; color: "#d8dfe8" }
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        MarvinButton { glyph: "caret-left"; text: "К обновлениям"; variant: "link"; onClicked: shell.go("settings", "", 4) }
        Item { Layout.fillWidth: true }
        Txt { visible: !journal.slim; text: "Установлено   " + (journal.update.current || ""); color: Theme.muted; size: 16 }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 12
        ColumnLayout {
            Layout.fillWidth: true; spacing: 3
            Txt { Layout.fillWidth: true; text: journal.scope === "offer" ? "Изменения обновления" : "История версий"; size: journal.slim ? 24 : 34; strong: true }
            Txt { Layout.fillWidth: true; text: journal.scope === "offer" ? journal.update.current + "   →   " + (journal.update.target || journal.update.historyTarget || "") : "Установлено   " + journal.update.current; size: 18; color: Theme.muted; visible: journal.slim || journal.scope === "offer" }
        }
        Choice {
            objectName: "historyModuleFilter"
            Accessible.name: "Фильтр по модулю"
            Layout.minimumWidth: journal.slim ? 152 : 190
            Layout.preferredWidth: Layout.minimumWidth
            model: journal.modules.map(m => m ? journal.selection.modules[m] : "Все модули")
            currentIndex: Math.max(0, journal.modules.indexOf(journal.selection.module || ""))
            onActivated: index => { journal.folded = ""; journal.request(journal.selection.version || "", journal.modules[index], 0, 0) }
        }
    }
    Txt { Layout.fillWidth: true; visible: !!journal.update[journal.scope+"Notice"]; text: journal.update[journal.scope+"Notice"] || ""; color: Theme.amber }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }

    GridLayout {
        columns: journal.slim ? 1 : 2
        Layout.fillWidth: true; rowSpacing: 12; columnSpacing: 36
        ColumnLayout {
            Layout.alignment: Qt.AlignTop; Layout.preferredWidth: journal.slim ? -1 : 275; Layout.fillWidth: journal.slim
            spacing: 6
            Txt { visible: !journal.slim; text: "Выпуски"; strong: true; size: 18; Layout.bottomMargin: 5 }
            Repeater {
                model: journal.slim ? [] : journal.releases
                delegate: AbstractButton {
                    id: selector
                    required property var modelData
                    readonly property bool active: modelData.version === journal.selection.version
                    objectName: "historyVersion-" + modelData.version
                    Accessible.name: modelData.version + (active && journal.expanded ? ", свернуть" : ", раскрыть")
                    Layout.fillWidth: true; implicitHeight: 68; hoverEnabled: true
                    onClicked: journal.select(modelData.version)
                    background: Rectangle {
                        radius: 7; color: selector.active ? Theme.selected : selector.hovered ? Theme.hover : "transparent"
                        border.color: selector.visualFocus ? Theme.blue : "transparent"
                        Rectangle { visible: selector.active; color: Theme.blue; implicitWidth: 3; height: parent.height-18; anchors.verticalCenter: parent.verticalCenter; radius: 2 }
                    }
                    contentItem: RowLayout {
                        anchors.fill: parent; anchors.margins: 12
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Txt { text: selector.modelData.version; size: 19; strong: true; color: selector.active ? Theme.blue : Theme.text }
                            Txt { text: journal.dateLabel(selector.modelData.date) + (selector.modelData.version === journal.update.current ? "  ·  Установлена" : ""); size: 16; color: Theme.muted }
                        }
                        Glyph { symbol: selector.active && journal.expanded ? "caret-down" : "caret-right"; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
                    }
                }
            }
            Choice {
                visible: journal.slim && journal.releases.length > 0
                Layout.fillWidth: true
                Accessible.name: "Выбор выпуска"
                model: journal.releases.map(r => r.version)
                currentIndex: model.indexOf(journal.selection.version || "")
                onActivated: index => { journal.folded = ""; journal.request(model[index], journal.selection.module || "", 0, journal.selection.offset || 0) }
            }
            RowLayout {
                visible: journal.selection.indexPages > 1
                MarvinButton { glyph: "caret-left"; hint: "Предыдущие выпуски"; enabled: journal.selection.offset > 0; onClicked: journal.request("", journal.selection.module, 0, journal.selection.offset - 1) }
                MarvinButton { glyph: "caret-right"; hint: "Следующие выпуски"; enabled: journal.selection.offset + 1 < journal.selection.indexPages; onClicked: journal.request("", journal.selection.module, 0, journal.selection.offset + 1) }
            }
        }
        ColumnLayout {
            Layout.alignment: Qt.AlignTop; Layout.fillWidth: true; spacing: journal.slim ? 10 : 16
            Txt { visible: !journal.selection.version; text: "Сохранённого описания пока нет."; size: 17; color: Theme.muted }
            RowLayout {
                visible: !!journal.selection.version; Layout.fillWidth: true; spacing: 12
                Txt { text: journal.selection.version || ""; size: journal.slim ? 24 : 34; strong: true }
                Badge { text: (journal.selection.version || "").includes("preview") ? "Preview" : "Stable"; ink: Theme.blue }
                Badge { visible: !!journal.selection.version && journal.selection.version === journal.update.current; text: "Установлена"; ink: Theme.green }
            }
            RowLayout {
                visible: !!journal.selection.version
                Txt { text: journal.dateLabel(journal.selection.date); size: 18; color: Theme.muted }
                MarvinButton { variant: "link"; glyph: journal.expanded ? "caret-down" : "caret-right"; text: journal.expanded ? "Свернуть" : "Развернуть"; onClicked: journal.select(journal.selection.version) }
            }
            Repeater {
                model: journal.expanded ? journal.entries.filter(r => !!r.message) : []
                delegate: Txt { required property var modelData; Layout.fillWidth: true; text: modelData.message; color: Theme.muted; size: 17 }
            }
            ColumnLayout {
                visible: journal.expanded && journal.blocks(true).length > 0
                Layout.fillWidth: true; spacing: 12
                RowLayout {
                    Glyph { symbol: "warning"; color: Theme.amber; Layout.preferredWidth: 23; Layout.preferredHeight: 23 }
                    Txt { text: "Важно при обновлении"; size: 21; strong: true }
                    Rectangle { Layout.fillWidth: true; color: Theme.amber; opacity: .44; implicitHeight: 1 }
                }
                GridLayout {
                    objectName: "historyImportantGrid"
                    Layout.fillWidth: true; columns: width >= 820 ? 2 : 1; uniformCellWidths: true; columnSpacing: 32; rowSpacing: 14
                    Repeater { model: journal.blocks(true); delegate: ModuleGroup { required property var modelData; block: modelData } }
                }
            }
            RowLayout {
                objectName: "historyWhatsNew"
                visible: journal.expanded && journal.blocks(false).length > 0
                Layout.fillWidth: true; spacing: 12
                Txt { text: "Что нового"; size: 21; strong: true }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            }
            GridLayout {
                objectName: "historyChangeGrid"
                visible: journal.expanded
                Layout.fillWidth: true; columns: width >= 820 ? 2 : 1; uniformCellWidths: true; columnSpacing: 32; rowSpacing: 18
                Repeater { model: journal.blocks(false); delegate: ModuleGroup { required property var modelData; block: modelData } }
            }
            RowLayout {
                visible: journal.expanded && journal.selection.pages > 1
                MarvinButton { glyph: "caret-left"; hint: "Предыдущие изменения"; enabled: journal.selection.page > 0; onClicked: journal.request(journal.selection.version, journal.selection.module, journal.selection.page - 1, journal.selection.offset) }
                Txt { text: (journal.selection.page+1) + " / " + journal.selection.pages; color: Theme.muted }
                MarvinButton { glyph: "caret-right"; hint: "Следующие изменения"; enabled: journal.selection.page+1 < journal.selection.pages; onClicked: journal.request(journal.selection.version, journal.selection.module, journal.selection.page + 1, journal.selection.offset) }
            }
        }
    }
    Shortcut { sequence: "Escape"; onActivated: shell.go("settings", "", 4) }
}
