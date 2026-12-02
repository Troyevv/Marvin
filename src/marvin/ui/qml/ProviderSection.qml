import QtQuick
import QtQuick.Layouts

Card {
    id: section
    required property var spec
    required property var observation
    required property string stage
    property int filter: 0
    readonly property var observed: observation || ({})
    readonly property var shownRows: (observed.rows || []).filter(matches)
    readonly property string kind: spec.kind
    readonly property string unavailable: "Источник недоступен · " + stage
    readonly property bool hero: kind === "hero"
    readonly property bool tiny: width < 520
    signal openTab(int index)
    signal journalRequested
    signal diskSelected(string path)
    property string selectedDisk: ""
    property bool moduleEnabled: true
    function matches(row) {
        const cells = row.map(c => typeof c === "string" ? c : (c.text || "") + " " + (c.detail || "")).join(
                  " ").toLowerCase();
        const key = (spec.filters || [])[filter] || "";
        const needle = ({
                            "Ошибки": "ошиб",
                            "Предупреждения": "предупреж",
                            "Информация": "информ"
                        })[key] || key.toLowerCase();
        return cells.includes(search.text.trim().toLowerCase()) && (!filter || cells.includes(needle));
    }
    pad: 0
    spacing: 0
    Layout.minimumHeight: kind === "kpi" ? 150 : kind === "hero" ? (spec.stats ? 278 : 143) : 0
    color: hero ? "#202128" : Theme.surface
    objectName: "section-" + spec.id
    component Rule: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.border
    }
    component Inset: ColumnLayout {
        Layout.fillWidth: true
        Layout.leftMargin: 21
        Layout.rightMargin: 21
        Layout.topMargin: 18
        Layout.bottomMargin: 18
        spacing: 14
    }
    Inset {
        visible: section.kind === "kpi"
        Layout.minimumHeight: 110
        RowLayout {
            Layout.fillWidth: true
            Txt {
                text: section.spec.title
                size: 14
                color: Theme.muted
                Layout.fillWidth: true
            }
            Glyph {
                symbol: section.spec.icon || "pulse"
            }
        }
        Txt {
            text: section.observed.value ?? "—"
            size: 30
            strong: true
            font.letterSpacing: -.8
            Layout.fillWidth: true
        }
        Txt {
            text: section.observed.detail || section.unavailable
            color: Theme.muted
            size: 13
            Layout.fillWidth: true
        }
    }
    Inset {
        visible: section.kind !== "kpi" && section.kind !== "drives"
        GridLayout {
            Layout.fillWidth: true
            columns: section.tiny && section.spec.search ? 1 : 2
            columnSpacing: 14
            rowSpacing: 10
            RowLayout {
                Layout.fillWidth: true
                spacing: 15
                Tile {
                    visible: section.hero
                    glyph: section.spec.icon || "planet"
                    ink: Theme.amber
                    implicitWidth: section.spec.stats ? 78 : 58
                    implicitHeight: implicitWidth
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    Txt {
                        visible: section.hero
                        text: section.observed.category || section.spec.title.toUpperCase()
                        font.letterSpacing: 1.4
                        size: 12
                        color: Theme.muted
                    }
                    Txt {
                        text: section.hero ? section.observed.value || "Нет наблюдения" : section.observed.title
                                             || section.spec.title
                        size: section.hero ? (section.spec.stats ? 34 : 24) : 17
                        strong: true
                        Layout.fillWidth: true
                    }
                    Txt {
                        visible: !!text
                        text: section.observed.subtitle || section.spec.subtitle || (section.hero ? section.unavailable :
                                                                                                    "")
                        color: Theme.muted
                        size: 14
                        Layout.fillWidth: true
                    }
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                Entry {
                    id: search
                    visible: !!section.spec.search
                    implicitWidth: Math.min(290, section.width - 70)
                    placeholderText: section.spec.search || ""
                    objectName: "filter-" + section.spec.id
                    Accessible.name: placeholderText
                }
                Badge {
                    visible: !search.visible && !!text
                    text: section.observed.badge || (section.kind === "journal" ? "Локально" : Object.keys(
                                                                                      section.observed).length ? "" :
                                                                                                                 section.stage)
                    ink: section.observed.tone === "success" ? Theme.green : Theme.muted
                }
            }
        }
        Flow {
            visible: !!section.spec.filters
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 5
            Repeater {
                model: section.spec.filters || []
                MarvinButton {
                    required property int index
                    required property string modelData
                    text: modelData
                    variant: "ghost"
                    objectName: "filter-" + section.spec.id + "-" + index
                    selected: index === section.filter
                    onClicked: section.filter = index
                }
            }
        }
    }
    GridLayout {
        visible: !!section.spec.stats
        Layout.fillWidth: true
        Layout.margins: 20
        uniformCellWidths: true
        columns: section.width < 540 ? 2 : (section.spec.stats || []).length || 1
        columnSpacing: 10
        rowSpacing: 8
        Repeater {
            model: section.spec.stats || []
            Card {
                required property int index
                required property string modelData
                Layout.fillWidth: true
                color: "#202329"
                pad: 12
                Txt {
                    text: modelData
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                Txt {
                    text: (section.observed.stats || [])[index] || "—"
                    size: 22
                    strong: true
                    Layout.fillWidth: true
                }
            }
        }
    }
    MarvinButton {
        visible: section.spec.id === "lastSession" || section.spec.id === "condition"
        Layout.alignment: Qt.AlignRight
        Layout.rightMargin: 20
        text: section.spec.id === "lastSession" ? "Подробнее" : "Конфигурация"
        variant: "link"
        onClicked: section.openTab(section.spec.id === "lastSession" ? 4 : 1)
    }
    ProviderTable {
        visible: section.kind === "table"
        Layout.fillWidth: true
        columns: section.spec.columns || []
        rows: section.shownRows
        weights: section.observed.weights || section.spec.weights || []
        emptyText: section.observed.rows?.length ? "Записи по заданному фильтру не найдены" : section.unavailable
    }
    Inset {
        visible: section.kind === "pairs" || section.kind === "bars"
        Notice {
            Layout.fillWidth: true
            visible: !!section.spec.callout
            message: section.observed.callout || section.unavailable
        }
        Repeater {
            model: section.spec.labels || []
            ColumnLayout {
                id: propertyRow
                required property string modelData
                required property int index
                readonly property var field: (section.observed.fields || [])[index] || ({})
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    Txt {
                        text: propertyRow.modelData
                        color: Theme.muted
                        Layout.fillWidth: section.spec.id !== "storage"
                        Layout.preferredWidth: section.spec.id === "storage" ? Math.min(210, section.width * .30) : 125
                        size: 14
                    }
                    Bar {
                        visible: section.spec.id === "storage"
                        Layout.fillWidth: true
                        value: propertyRow.field.percent || 0
                    }
                    Txt {
                        text: propertyRow.field.text || "—"
                        size: 14
                        strong: true
                        horizontalAlignment: Text.AlignRight
                        Layout.maximumWidth: section.width * .6
                    }
                }
                Bar {
                    visible: section.spec.id === "condition"
                    Layout.fillWidth: true
                    value: propertyRow.field.percent || 0
                    ink: Theme.green
                }
                Rule {
                    visible: section.kind === "pairs"
                }
            }
        }
    }
    GridLayout {
        visible: section.kind === "coverage" || section.kind === "drives" || section.kind === "notes"
        columns: section.width < 690 ? 1 : section.kind === "coverage" ? 3 : 2
        uniformCellWidths: true
        Layout.fillWidth: true
        Layout.margins: 15
        rowSpacing: 12
        columnSpacing: 14
        Repeater {
            model: section.kind === "coverage" ? (section.spec.labels || []).map((t, i) => Object.assign({
                                                                                                             title: t
                                                                                                         }, (section.observed.cards
                                                                                                             || [])[i])) :
                                                 (section.observed.cards || []).filter(c => (section.kind !== "notes"
                                                                                            || !!c.archived === (
                                                                                                section.filter === 1))
                                                 && (c.title + " " + c.detail).toLowerCase().includes(
                                                     search.text.toLowerCase()))
            Card {
                required property var modelData
                Layout.fillWidth: true
                Layout.fillHeight: true
                pad: 17
                color: section.kind === "drives" && modelData.path === section.selectedDisk ? "#202532" : "#1c1f25"
                border.color: section.kind === "drives" && modelData.path === section.selectedDisk ? Theme.blue :
                                                                                                     Theme.border

                RowLayout {
                    Layout.fillWidth: true
                    Glyph {
                        symbol: section.kind === "drives" ? "hard-drives" : section.kind === "notes" ? "book-open" :
                                                                                                       "database"

                    }
                    Txt {
                        text: modelData.title || "—"
                        strong: true
                        size: 16
                        Layout.fillWidth: true
                    }
                }
                Txt {
                    text: modelData.detail || section.unavailable
                    color: Theme.muted
                    size: 14
                    Layout.fillWidth: true
                }
                Bar {
                    visible: section.kind === "drives"
                    Layout.fillWidth: true
                    value: modelData.percent || 0
                }
                Txt {
                    visible: !!modelData.foot
                    text: modelData.foot || ""
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                TapHandler {
                    enabled: section.kind === "drives"
                    onTapped: section.diskSelected(modelData.path)
                }
                Accessible.role: section.kind === "drives" ? Accessible.Button : Accessible.StaticText
                Accessible.name: modelData.title || ""
                activeFocusOnTab: section.kind === "drives"
                Keys.onReturnPressed: if (section.kind === "drives")
                                          section.diskSelected(modelData.path)
            }
        }
        Txt {
            visible: section.kind !== "coverage" && !(section.observed.cards || []).length
            text: section.unavailable
            color: Theme.muted
            Layout.fillWidth: true
        }
    }
    Inset {
        visible: section.kind === "missions" || section.kind === "journal"
        Repeater {
            model: section.observed.missions || []
            RowLayout {
                Layout.minimumHeight: 126
                required property var modelData
                Layout.fillWidth: true
                spacing: 15
                Tile {
                    glyph: "crosshair"
                    ink: Theme.amber
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Txt {
                        text: modelData.title
                        size: 16
                        strong: true
                        Layout.fillWidth: true
                    }
                    Txt {
                        text: modelData.detail || ""
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                    Bar {
                        value: modelData.percent || 0
                        Layout.fillWidth: true
                        ink: Theme.amber
                    }
                }
                ColumnLayout {
                    Txt {
                        text: modelData.reward || ""
                        strong: true
                        size: 19
                        color: Theme.amber
                    }
                    Txt {
                        text: modelData.deadline || ""
                        size: 13
                        color: Theme.muted
                    }
                    Txt {
                        text: modelData.progress || ""
                        size: 13
                        color: Theme.muted
                    }
                }
            }
        }
        Txt {
            visible: section.kind === "missions" && !(section.observed.missions || []).length
            text: section.unavailable
            color: Theme.muted
        }
        Txt {
            visible: section.kind === "journal"
            text: "Папка журналов Elite Dangerous"
            color: Theme.muted
        }
        Entry {
            visible: section.kind === "journal"
            Layout.fillWidth: true
            readOnly: true
            text: section.observed.path || ""
            placeholderText: "Источник не задан"
        }
        Flow {
            visible: section.kind === "journal"
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 10
            MarvinButton {
                text: "Выбрать папку"
                glyph: "folder-open"
                enabled: section.moduleEnabled
                onClicked: section.journalRequested()
            }
            MarvinButton {
                text: "Импортировать историю · R2"
                enabled: false
            }
        }
    }
    Inset {
        visible: !!section.spec.actions || !!section.spec.rowAction && !section.shownRows.length
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 10
            Repeater {
                model: section.spec.actions || [section.spec.rowAction || ""]
                MarvinButton {
                    required property string modelData
                    enabled: false
                    text: modelData + " · " + section.stage
                }
            }
        }
    }
}
