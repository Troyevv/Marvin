import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: picker
    required property string revision
    required property var allowed
    signal addProjects(var projects)
    signal saveProjects(var projects)
    property bool editing: false
    property string original: ""
    readonly property var draft: manual.text.split(",").map(n => n.trim()).filter(Boolean)
    readonly property bool validDraft: draft.length <= 30 && draft.every(n => /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_.-]{1,100}$/.test(n))
    readonly property bool manualConflict: editing && original !== allowed.join(", ")

    property bool opened: false
    property string ticket: ""
    property string state: ""
    property string query: ""
    property var names: []
    property string nextCursor: ""
    property var previous: []
    property string cursor: ""
    property var selected: []
    readonly property var existing: allowed.map(name => name.toLowerCase())
    readonly property var additions: selected.filter(name => !existing.includes(name.toLowerCase()))
    spacing: 10

    function reset() {
        opened = false
        ticket = ""; names = []; nextCursor = ""; previous = []; selected = []
        cursor = ""; query = ""; state = ""; search.clear()
    }
    function loadPage(after) {
        cursor = after
        names = []; nextCursor = ""; state = "loading"
        ticket = Date.now().toString(36) + Math.random().toString(36).slice(2)
        panel.githubProjects(ticket,revision,query,cursor)
    }
    function findProjects() {
        query = search.text.trim()
        previous = []
        loadPage("")
    }
    onVisibleChanged: if (!visible) {
        if (opened) reset()
        editing = false
    }
    onRevisionChanged: if (opened) reset()
    Connections {
        target: panel
        function onGithubProjectsLoaded(key, page) {
            if (!picker.opened || key !== picker.ticket) return
            picker.state = page.state
            picker.names = page.repositories || []
            picker.nextCursor = page.next_cursor || ""
        }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 7
        Txt { Layout.fillWidth: true; text: qsTranslate("ProjectPicker", "Allowed projects"); strong: true; size: 17 }
        Badge { text: String(picker.allowed.length); ink: picker.allowed.length ? Theme.blue : Theme.muted }
    }
    Flow {
        visible: !picker.editing && picker.allowed.length > 0
        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 6
        Repeater {
            model: picker.allowed
            Rectangle {
                id: chip
                required property string modelData
                width: Math.min(picker.width, tag.implicitWidth + 18); height: tag.implicitHeight + 10
                radius: 6; color: Theme.raised
                RowLayout {
                    id: tag
                    anchors.centerIn: parent; width: parent.width - 18; spacing: 7
                    Glyph { symbol: "folder"; color: Theme.blue; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                    Txt { Layout.fillWidth: true; text: chip.modelData; size: 15; wrapMode: Text.WrapAnywhere }
                }
            }
        }
    }
    Txt { visible: !picker.editing && !picker.allowed.length; text: qsTranslate("ProjectPicker", "No projects selected yet"); color: Theme.muted; Layout.fillWidth: true }
    Flow {
        visible: !picker.editing && !picker.opened
        Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 8
        MarvinButton {
            objectName: "chooseGithubProjects"; visible: !!picker.revision
            text: qsTranslate("ProjectPicker", "Choose from GitHub"); variant: "primary"; glyph: "folder-open"; implicitHeight: 42
            onClicked: { picker.opened = true; picker.findProjects() }
        }
        MarvinButton {
            objectName: "editProjectList"
            text: picker.allowed.length ? qsTranslate("ProjectPicker", "Edit manually") : qsTranslate("ProjectPicker", "Enter manually")
            variant: picker.revision ? "ghost" : "normal"; glyph: "note-pencil"; implicitHeight: 42
            onClicked: { picker.original = picker.allowed.join(", "); manual.text = picker.original; picker.editing = true; manual.forceActiveFocus() }
        }
    }
    ColumnLayout {
        visible: picker.editing; Layout.fillWidth: true; spacing: 7
        Entry {
            id: manual; objectName: "projectNamesEntry"; Layout.fillWidth: true
            implicitHeight: 43; font.pixelSize: 16
            Accessible.name: qsTranslate("ProjectPicker", "Comma-separated allowed projects"); placeholderText: qsTranslate("ProjectPicker", "Owner/repository, comma-separated")
        }
        Txt { visible: !picker.validDraft || picker.manualConflict; Layout.fillWidth: true; color: Theme.amber
            text: picker.manualConflict ? qsTranslate("ProjectPicker", "List changed. Close and reopen the editor.") :
                  qsTranslate("ProjectPicker", "Enter up to 30 comma-separated owner/repository pairs.") }
        RowLayout {
            MarvinButton {
                objectName: "saveProjectNames"; text: qsTranslate("ProjectPicker", "Save"); variant: "primary"; glyph: "check"
                enabled: picker.validDraft && !picker.manualConflict
                onClicked: { picker.saveProjects(picker.draft); picker.editing = false }
            }
            MarvinButton { text: qsTranslate("ProjectPicker", "Cancel"); variant: "ghost"; onClicked: picker.editing = false }
        }
    }
    ColumnLayout {
        visible: picker.opened; Layout.fillWidth: true; spacing: 9
        RowLayout {
            Layout.fillWidth: true; spacing: 9
            Tile { glyph: "folder-open"; implicitWidth: 35; implicitHeight: 35 }
            Txt { Layout.fillWidth: true; text: qsTranslate("ProjectPicker", "GitHub repositories"); size: 18; strong: true }
            MarvinButton { glyph: "x"; hint: qsTranslate("ProjectPicker", "Close list"); variant: "ghost"; onClicked: picker.reset() }
        }
        RowLayout {
            Layout.fillWidth: true
            Entry {
                id: search; objectName: "githubProjectSearch"
                Layout.fillWidth: true; implicitHeight: 43; font.pixelSize: 16; maximumLength: 100; placeholderText: qsTranslate("ProjectPicker", "Search repositories")
                Accessible.name: placeholderText
                onAccepted: if (picker.state !== "loading") picker.findProjects()
            }
            MarvinButton { objectName: "searchGithubProjects"; glyph: "magnifying-glass"; hint: qsTranslate("ProjectPicker", "Find"); enabled: picker.state !== "loading"; onClicked: picker.findProjects() }
        }
        StatusLabel {
            visible: picker.state !== "ready" || !picker.names.length
            Layout.fillWidth: true; glyph: picker.state === "unavailable" ? "warning" : "magnifying-glass"
            label: picker.state === "loading" ? qsTranslate("ProjectPicker", "Loading list…") : picker.state === "unavailable" ?
                   qsTranslate("ProjectPicker", "GitHub list unavailable. Enter a project manually.") : qsTranslate("ProjectPicker", "No repositories found")
        }
        ListView {
            id: results
            visible: count > 0; Layout.fillWidth: true
            Layout.preferredHeight: Math.min(count,4) * 62
            clip: true; spacing: 3
            boundsBehavior: Flickable.StopAtBounds
            model: picker.names
            ScrollBar.vertical: MarvinScrollBar {}
            delegate: MarvinButton {
                id: option
                required property string modelData
                required property int index
                objectName: "github-project-" + modelData
                readonly property bool included: picker.existing.includes(modelData.toLowerCase())
                readonly property bool chosen: picker.selected.some(name => name.toLowerCase() === modelData.toLowerCase())
                width: results.width - (results.count > 4 ? 12 : 0); height: 59
                enabled: !included && (chosen || picker.allowed.length + picker.additions.length < 30)
                selected: included || chosen
                Accessible.checkable: true; Accessible.checked: selected
                Accessible.name: modelData + (included ? qsTranslate("ProjectPicker", ", already allowed") : "")
                onActiveFocusChanged: if (activeFocus) results.positionViewAtIndex(index,ListView.Contain)
                background: Rectangle {
                    radius: 7
                    color: option.selected ? Theme.selected : option.hovered ? Theme.hover : Theme.bg
                    border.color: option.visualFocus || option.chosen ? Theme.blue : Theme.border
                }
                contentItem: RowLayout {
                    spacing: 10
                    Glyph { symbol: "folder"; color: option.selected ? Theme.blue : Theme.muted; Layout.preferredWidth: 23; Layout.preferredHeight: 23 }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 1
                        Txt { Layout.fillWidth: true; text: option.modelData.split("/")[1]; size: 17; strong: true; maximumLineCount: 1; elide: Text.ElideRight }
                        Txt { Layout.fillWidth: true; text: option.modelData.split("/")[0]; size: 14; color: Theme.muted; maximumLineCount: 1; elide: Text.ElideRight }
                    }
                    Badge { visible: option.included; text: qsTranslate("ProjectPicker", "Allowed"); ink: Theme.muted }
                    Glyph { symbol: option.selected ? "check-circle" : "circle"; color: option.selected ? Theme.blue : Theme.muted }
                }
                hint: modelData
                onClicked: picker.selected = chosen ? picker.selected.filter(name => name.toLowerCase() !== modelData.toLowerCase()) : picker.selected.concat(modelData)
            }
        }
        Flow {
            visible: picker.additions.length > 0
            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 5
            Repeater {
                model: picker.additions
                MarvinButton {
                    required property string modelData
                    id: pickedRepo
                    width: Math.min(implicitWidth,picker.width)
                    text: modelData; glyph: "x"; hint: qsTranslate("ProjectPicker", "Deselect: ") + modelData
                    Accessible.name: hint; variant: "ghost"
                    contentItem: RowLayout {
                        Glyph { symbol: "x"; Layout.preferredWidth: 14; Layout.preferredHeight: 14 }
                        Txt { Layout.fillWidth: true; text: pickedRepo.modelData; size: 14; maximumLineCount: 1; elide: Text.ElideRight }
                    }
                    onClicked: picker.selected = picker.selected.filter(name => name !== modelData)
                }
            }
        }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 6
            MarvinButton {
                objectName: "previousGithubProjects"
                visible: picker.previous.length > 0; enabled: picker.state !== "loading"; text: qsTranslate("ProjectPicker", "Back")
                onClicked: {
                    const last = picker.previous[picker.previous.length-1]
                    picker.previous = picker.previous.slice(0,-1); picker.loadPage(last)
                }
            }
            MarvinButton {
                objectName: "nextGithubProjects"
                visible: !!picker.nextCursor; text: qsTranslate("ProjectPicker", "Next")
                onClicked: { picker.previous = picker.previous.concat(picker.cursor); picker.loadPage(picker.nextCursor) }
            }
            MarvinButton {
                objectName: "addGithubProjects"
                enabled: picker.state === "ready" && picker.additions.length > 0 && picker.allowed.length + picker.additions.length <= 30
                text: qsTranslate("ProjectPicker", "Add projects"); implicitHeight: 42; count: picker.additions.length; variant: "primary"
                onClicked: { picker.addProjects(picker.additions); picker.reset() }
            }
        }
    }
}
