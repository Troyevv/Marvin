import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: picker
    required property string revision
    required property var allowed
    signal addProjects(var projects)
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
    spacing: 6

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
    MarvinButton {
        objectName: "chooseGithubProjects"
        text: picker.opened ? "Закрыть список GitHub" : "Выбрать из GitHub"
        glyph: "folder-open"
        onClicked: {
            if (picker.opened) { picker.reset(); return }
            picker.opened = true
            picker.findProjects()
        }
    }
    ColumnLayout {
        visible: picker.opened; Layout.fillWidth: true; spacing: 6
        RowLayout {
            Layout.fillWidth: true
            Entry {
                id: search; objectName: "githubProjectSearch"
                Layout.fillWidth: true; maximumLength: 100; placeholderText: "Поиск по репозиториям"
                Accessible.name: placeholderText
                onAccepted: if (picker.state !== "loading") picker.findProjects()
            }
            MarvinButton { objectName: "searchGithubProjects"; glyph: "magnifying-glass"; hint: "Найти"; enabled: picker.state !== "loading"; onClicked: picker.findProjects() }
        }
        StatusLabel {
            visible: picker.state !== "ready" || !picker.names.length
            Layout.fillWidth: true; glyph: picker.state === "unavailable" ? "warning" : "magnifying-glass"
            label: picker.state === "loading" ? "Загрузка списка…" : picker.state === "unavailable" ?
                   "Список GitHub недоступен. Можно указать проект вручную." : "Репозитории не найдены"
        }
        Repeater {
            model: picker.names
            MarvinButton {
                id: option
                required property string modelData
                objectName: "github-project-" + modelData
                readonly property bool included: picker.existing.includes(modelData.toLowerCase())
                readonly property bool chosen: picker.selected.some(name => name.toLowerCase() === modelData.toLowerCase())
                Layout.fillWidth: true
                enabled: !included && (chosen || picker.allowed.length + picker.additions.length < 30)
                selected: included || chosen
                Accessible.checkable: true; Accessible.checked: selected
                Accessible.name: modelData + (included ? ", уже разрешён" : "")
                glyph: selected ? "check-circle" : "circle"
                text: modelData; variant: "ghost"
                contentItem: RowLayout {
                    Glyph { symbol: option.glyph; color: option.selected ? Theme.blue : Theme.muted }
                    Txt { Layout.fillWidth: true; text: option.text; wrapMode: Text.WrapAnywhere; size: 14 }
                }
                implicitHeight: Math.max(32, contentItem.implicitHeight + 8)
                onClicked: picker.selected = chosen ? picker.selected.filter(name => name.toLowerCase() !== modelData.toLowerCase()) : picker.selected.concat(modelData)
            }
        }
        Flow {
            Layout.fillWidth: true; Layout.preferredHeight: implicitHeight; spacing: 6
            MarvinButton {
                objectName: "previousGithubProjects"
                visible: picker.previous.length > 0; enabled: picker.state !== "loading"; text: "Назад"
                onClicked: {
                    const last = picker.previous[picker.previous.length-1]
                    picker.previous = picker.previous.slice(0,-1); picker.loadPage(last)
                }
            }
            MarvinButton {
                objectName: "nextGithubProjects"
                visible: !!picker.nextCursor; text: "Далее"
                onClicked: { picker.previous = picker.previous.concat(picker.cursor); picker.loadPage(picker.nextCursor) }
            }
            MarvinButton {
                objectName: "addGithubProjects"
                enabled: picker.state === "ready" && picker.additions.length > 0 && picker.allowed.length + picker.additions.length <= 30
                text: "Добавить выбранные"; count: picker.additions.length; variant: "primary"
                onClicked: { picker.addProjects(picker.additions); picker.reset() }
            }
        }
    }
}
