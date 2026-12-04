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
    readonly property bool hasRows: observed.rows != null
    readonly property string unavailable: !moduleEnabled ? "Модуль выключен" : detail.ed ? "В журнале нет соответствующего наблюдения" : "Источник не сообщил значение"
    readonly property bool hero: kind === "hero"
    readonly property bool tiny: width < (["processes","applications","materials"].includes(spec.id) ? 820 : 650)
    signal openTab(int index)
    signal filterMaterials(string query, int category)
    onFilterChanged: if (spec.id === "materials") filterMaterials(search.text, filter)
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
    Layout.minimumHeight: kind === "kpi" ? (detail.ed ? 94 : detail.width < 820 ? 139 : 150)
        : kind === "hero" ? (spec.stats ? (width < 820 ? 363 : 283) : (detail.ed ? 92 : width < 820 ? 181 : 143))
        : spec.id === "storage" ? (width < 820 ? 468 : 447) : 0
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
        Layout.minimumHeight: detail.width < 820 ? 98 : 110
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
            visible: !!text
            text: section.observed.detail || (section.observed.value == null || section.observed.value === "—" ? section.unavailable : "")
            color: Theme.muted
            size: 13
            Layout.fillWidth: true
        }
    }
    Inset {
        visible: section.kind !== "kpi"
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
                Choice {
                    visible: section.spec.id === "events"
                    objectName: "levelFilter"
                    enabled: section.hasRows
                    model: section.spec.filters || []
                    currentIndex: section.filter
                    onActivated: index => section.filter = index
                }
                Entry {
                    id: search
                    maximumLength: 128
                    onTextEdited: if (section.spec.id === "materials") section.filterMaterials(text, section.filter)
                    enabled: section.hasRows
                    visible: !!section.spec.search
                    implicitWidth: Math.min(section.spec.id === "events" ? 205 : 290,section.width - 70)
                    placeholderText: section.spec.search || ""
                    objectName: "filter-" + section.spec.id
                    Accessible.name: placeholderText
                }
                Badge {
                    visible: !search.visible && !!text
                    text: section.observed.badge || (Object.keys(section.observed).length ? "" : section.stage)
                    ink: section.observed.tone === "success" ? Theme.green : Theme.muted
                }
            }
        }
    }
    Item {
        visible: section.spec.id === "materials"
        Layout.fillWidth: true
        Layout.preferredHeight: 88
        Tabs {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: 24
            anchors.rightMargin: 24
            anchors.verticalCenter: parent.verticalCenter
            enabled: section.hasRows
            labels: section.spec.filters || []
            selected: section.filter
            onPick: index => section.filter = index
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
                color: Theme.bg
                pad: 12
                Txt {
                    text: modelData
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                Txt {
                    text: {
                        if (!index && section.spec.id === "lastSession" && section.observed.active_since) {
                            const elapsed = Math.max(0, Math.floor((detail.displayTime-Date.parse(section.observed.active_since))/60000))
                            if (Number.isFinite(elapsed)) return (elapsed >= 60 ? Math.floor(elapsed/60)+" ч " : "") + elapsed%60 + " мин"
                        }
                        return (section.observed.stats || [])[index] || "—"
                    }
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
    GridLayout {
        id: stockGrid
        readonly property bool active: ["materials","cargo","fleet"].includes(section.spec.id)
        visible: active; Layout.fillWidth: true; Layout.margins: 14
        columns: width >= 760 ? 3 : width >= 460 ? 2 : 1
        uniformCellWidths: true; columnSpacing: 8; rowSpacing: 6
        Repeater {
            model: stockGrid.active ? section.shownRows : []
            Card {
                id: stockCard
                required property var modelData
                Layout.fillWidth: true; pad: 10; spacing: 4; color: Theme.bg
                readonly property bool material: section.spec.id === "materials"
                readonly property bool fleet: section.spec.id === "fleet"
                readonly property color ink: !material ? Theme.blue : modelData[1] === "Сырьё" ?
                        Theme.green : modelData[1] === "Промышленные" ? Theme.amber : Theme.blue
                RowLayout {
                    Layout.fillWidth: true
                    Glyph { symbol: stockCard.fleet ? "rocket-launch" : stockCard.material ?
                            (stockCard.modelData[1] === "Закодированные" ? "circuitry" : "stack") : "package"; color: stockCard.ink }
                    Txt { Layout.fillWidth: true; strong: true; size: 14; text: stockCard.modelData[0] }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; color: Theme.muted; size: 12
                        text: stockCard.material ? stockCard.modelData[1] : stockCard.modelData[2] }
                    Badge { text: stockCard.material ? stockCard.modelData[2] : stockCard.modelData[1]; ink: stockCard.ink }
                }
            }
        }
        Txt { visible: !section.shownRows.length; Layout.columnSpan: stockGrid.columns; Layout.fillWidth: true
            text: section.spec.id === "fleet" ? section.observed.subtitle || section.unavailable :
                  section.spec.id === "cargo" ? section.observed.subtitle || "Нет наблюдения состава груза" :
                  "Нет наблюдений для выбранной категории или поиска"; size: 13; color: Theme.muted }
    }
    ProviderTable {
        compactRows: section.spec.id === "events"
        visible: section.kind === "table" && !stockGrid.active
        Layout.fillWidth: true
        columns: section.spec.columns || []
        rows: section.shownRows
        weights: section.observed.weights || section.spec.weights || []
        emptyText: section.observed.rows?.length ? "По заданному фильтру записей нет" : section.hasRows ? "Источник пока не вернул записей" : section.unavailable
    }
    RowLayout {
        visible: section.kind === "vitals"; Layout.fillWidth: true; Layout.margins: 14; spacing: 14
        Rectangle {
            Layout.preferredWidth: Math.min(125, section.width*.22); Layout.preferredHeight: 115
            color: Theme.bg; radius: 6; border.color: Theme.border
            Loader {
                anchors.fill: parent; anchors.margins: 5; active: section.kind === "vitals"
                sourceComponent: ShipHologram { symbol: section.observed.silhouette || "unknown"; model: section.observed.model || "" }
            }
        }
        GridLayout {
            Layout.fillWidth: true; columns: 2; uniformCellWidths: true; rowSpacing: 14; columnSpacing: 12
            Repeater {
                model: section.kind === "vitals" ? section.spec.labels : []
                ColumnLayout {
                    id: vital
                    required property int index; required property string modelData
                    readonly property var field: section.observed.fields?.[index] || ({})
                    readonly property color tone: index === 1 ? (field.text === "Подняты" ? Theme.green :
                        field.text === "Опущены" ? Theme.amber : Theme.muted) : index === 0 ?
                        (field.percent != null && field.percent < 40 ? Theme.danger : Theme.green) : Theme.blue
                    Layout.fillWidth: true; spacing: 3
                    RowLayout {
                        Glyph { symbol: ["shield","shield-check","gas-pump","package"][vital.index]; color: vital.tone
                            implicitWidth: 15; implicitHeight: 15 }
                        Txt { text: vital.modelData; color: Theme.muted; size: 12 }
                    }
                    Txt { Layout.fillWidth: true; text: vital.field.text === "—" ? "Нет показания" : vital.field.text || "Нет показания"; strong: true; size: 15 }
                    Bar { visible: typeof vital.field.percent === "number"; value: vital.field.percent || 0; Layout.fillWidth: true; ink: vital.tone }
                }
            }
        }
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
                    visible: section.spec.id === "condition" && typeof propertyRow.field.percent === "number"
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
        visible: section.kind === "coverage"
        columns: section.width < 660 ? 1 : section.width < 820 ? 2 : 3
        uniformCellWidths: true
        Layout.fillWidth: true
        Layout.margins: 20
        rowSpacing: 14
        columnSpacing: 15
        Txt { visible: section.kind === "coverage" && !section.observed.cards?.length
            Layout.fillWidth: true; Layout.columnSpan: parent.columns; size: 13; color: Theme.muted
            text: "Архив пока не содержит званий и статистики пилота" }
        Repeater {
            model: section.kind === "coverage" ? section.observed.cards || [] : []
            Card {
                required property var modelData
                readonly property var record: modelData
                Layout.fillWidth: true
                Layout.minimumHeight: 78
                pad: 12
                color: Theme.bg
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Glyph {
                        visible: !!record.glyph; symbol: record.glyph || ""; color: Theme.amber
                        Layout.preferredWidth: 46; Layout.preferredHeight: 42
                        Accessible.role: Accessible.Graphic
                        Accessible.name: "Знак ступени Федерации пилотов"
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Txt { Layout.fillWidth: true; text: record.label; size: 14; color: Theme.muted }
                        Txt { Layout.fillWidth: true; text: record.detail || "—"; size: 16; strong: true }
                        Badge { text: record.foot || section.unavailable }
                    }
                }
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
