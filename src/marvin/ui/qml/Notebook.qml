import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: notebook
    required property var entries
    property bool loading: false
    property string problem: ""
    property bool archived: false
    property var liveEntries: []
    property string cursor: ""
    property int requestNumber: 0
    property bool appendPage: false
    readonly property var cards: entries.length ? entries : liveEntries
    function loadPage(append) {
        if (!visible || entries.length || typeof panel.readNotebook !== "function") return;
        loading = true; problem = ""; appendPage = append;
        if (!append) { cursor = ""; liveEntries = []; }
        panel.readNotebook(String(++requestNumber), archived, search.text.trim(), append ? cursor : "");
    }
    Timer { id: debounce; interval: 220; onTriggered: notebook.loadPage(false) }
    onVisibleChanged: if (visible) debounce.restart()
    onArchivedChanged: debounce.restart()
    Connections {
        target: panel
        ignoreUnknownSignals: true
        function onNotebookPage(id, page) {
            if (id !== String(notebook.requestNumber)) return;
            notebook.loading=false; notebook.problem=page.error || "";
            if (notebook.problem) return;
            let batch = page.entries.map(e => ({
                archived:e.archived, title:e.record.title, category:e.record.category,
                detail:[e.record.system,e.record.station,e.record.body,e.record.notes].filter(Boolean).join(" · "),
                foot:[e.record.source.kind,e.record.source.url,e.record.verified_at].filter(Boolean).join(" · ")
            }));
            notebook.liveEntries = notebook.appendPage ? notebook.liveEntries.concat(batch) : batch;
            notebook.cursor = page.next_cursor || "";
        }
    }
    readonly property var selectedRows: cards.filter(entry => !!entry.archived === archived &&
        (category.currentIndex === 0 || category.currentText === entry.category))
    spacing: 18
    RowLayout {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: qsTranslate("Notebook", "Personal notebook")
            subtitle: qsTranslate("Notebook", "User entries are stored separately from telemetry.")
        }
        MarvinButton {
            text: qsTranslate("Notebook", "Refresh")
            onClicked: notebook.loadPage(false)
        }
    }
    GridLayout {
        Layout.fillWidth: true
        Layout.topMargin: 16
        Layout.bottomMargin: 42
        columns: notebook.width > 600 ? 2 : 1
        columnSpacing: 20
        Tabs {
            labels: [qsTranslate("Notebook", "Entries"), qsTranslate("Notebook", "Archive")]
            selected: notebook.archived ? 1 : 0
            onPick: index => notebook.archived = index === 1
            Layout.preferredWidth: 180
        }
        Entry {
            id: search
            Layout.alignment: Qt.AlignRight
            Layout.preferredWidth: Math.min(320, notebook.width)
            maximumLength: 256
            onTextChanged: debounce.restart()
            placeholderText: qsTranslate("Notebook", "System, resource or entry text")
        }
        Choice {
            id: category
            Layout.columnSpan: parent.columns
            Layout.fillWidth: true
            model: [qsTranslate("Notebook", "All categories")].concat(notebook.cards.map(e => e.category).filter((v,i,a) => v && a.indexOf(v) === i))

        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: notebook.width < 800 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 18
        rowSpacing: 16
        Repeater {
            model: notebook.selectedRows
            Card {
                required property var modelData
                Layout.minimumHeight: 224
                Layout.fillWidth: true
                RowLayout {
                    Layout.fillWidth: true
                    Badge {
                        text: modelData.category || qsTranslate("Notebook", "Notes")
                    }
                    Item {
                        Layout.fillWidth: true
                    }

                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.title
                    size: 18
                    strong: true
                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.detail
                    color: Theme.muted
                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.foot || ""
                    size: 13
                    color: Theme.muted
                }
            }
        }
    }
    MarvinButton {
        visible: notebook.cursor.length > 0
        text: qsTranslate("Notebook", "Next page")
        onClicked: notebook.loadPage(true)
    }
    Notice {
        Layout.fillWidth: true
        visible: !!notebook.problem || notebook.loading || !notebook.selectedRows.length
        warning: !!notebook.problem
        message: notebook.problem ? Theme.error(notebook.problem) : notebook.loading ? qsTranslate("Notebook", "Reading notebook…") : qsTranslate("Notebook", "No entries match this filter.")
    }
}
