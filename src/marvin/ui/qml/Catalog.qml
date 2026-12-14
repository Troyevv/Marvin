import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: catalog
    spacing: 22
    property int filter: shell.listFilter
    property var shown: shell.modules.filter(m => (filter === 0 || (m.state === "running") === (filter === 1)) && (
                            m.title + " " + m.description).toLowerCase().includes(search.text.toLowerCase()))
    Heading {
        Layout.fillWidth: true
        title: qsTranslate("Catalog", "Modules")
        subtitle: qsTranslate("Catalog", "Pauses last until Marvin restarts. Switching a module off revokes its permissions.")
        Badge {
            text: qsTranslate("Catalog", "Enabled: ") + shell.activeModules + "/" + shell.modules.length
            ink: Theme.blue
        }
    }
    GridLayout {
        Layout.fillWidth: true
        Layout.minimumHeight: 70
        Layout.topMargin: 9
        Layout.bottomMargin: 12
        columns: catalog.width < 700 ? 1 : 2
        Tabs {
            labels: [qsTranslate("Catalog", "All modules"), qsTranslate("Catalog", "Active"), qsTranslate("Catalog", "Disabled")]
            selected: catalog.filter
            onPick: index => catalog.filter = index
            Layout.fillWidth: true
        }
        Entry {
            id: search
            placeholderText: qsTranslate("Catalog", "Find a module")
            Layout.preferredWidth: catalog.width < 700 ? 200 : 300
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: shell.width / shell.zoom <= 820 ? 1 : 3
        uniformCellWidths: true
        columnSpacing: 17
        rowSpacing: 14
        Repeater {
            model: catalog.shown
            ModuleCard {
                required property var modelData
                module: modelData
                catalog: true
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: !catalog.shown.length
        message: qsTranslate("Catalog", "No modules found. Change the search or filter.")
    }
    Card {
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Glyph {
                symbol: "shield-check"
            }
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: qsTranslate("Catalog", "Infrastructure")
                    size: 16
                    strong: true
                }
                Txt {
                    text: qsTranslate("Catalog", "Runtime and MCP Gateway run separately from user modules.")
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
            MarvinButton {
                text: qsTranslate("Catalog", "Connection")
                variant: "ghost"
                onClicked: shell.go("settings", "", 0)
            }
        }
    }
}
