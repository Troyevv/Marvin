import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: deck
    required property var groups
    property string expandedGroup: "Основные модули"
    property string selectedSlot: ""
    spacing: 8
    SectionTitle { title: "Оснащение"; glyph: "circuitry"; Layout.fillWidth: true }
    Txt { visible: !deck.groups.length; text: "Состав оснащения ещё не наблюдался"; color: Theme.muted }
    Repeater {
        model: deck.groups
        Card {
            id: group
            required property var modelData
            Layout.fillWidth: true; pad: 12; spacing: 8
            readonly property bool expanded: deck.expandedGroup === modelData.title
            RowLayout {
                Layout.fillWidth: true
                Tile { glyph: group.modelData.icon; ink: Theme.blue; implicitWidth: 34; implicitHeight: 34 }
                MarvinButton { text: group.modelData.title; Layout.fillWidth: true
                    onClicked: deck.expandedGroup = group.expanded ? "" : group.modelData.title }
                Badge { text: String(group.modelData.items.length); ink: Theme.blue }
                Glyph { symbol: group.expanded ? "caret-down" : "caret-right" }
            }
            Repeater {
                model: group.expanded ? group.modelData.items : []
                ColumnLayout {
                    id: moduleRow
                    required property var modelData
                    readonly property var info: modelData
                    Layout.fillWidth: true; spacing: 4
                    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                    RowLayout {
                        Layout.fillWidth: true
                        Badge { visible: !!moduleRow.info.rating; text: moduleRow.info.rating || ""; ink: Theme.blue }
                        Txt { Layout.fillWidth: true; strong: true; text: moduleRow.info.title; size: 15 }
                        ColumnLayout { visible: typeof moduleRow.info.health === "number"; Layout.preferredWidth: 64
                            Txt { text: Math.round(moduleRow.info.health || 0) + " %"; size: 12; color: Theme.muted }
                            Bar { Layout.fillWidth: true; value: moduleRow.info.health || 0
                                ink: value < 30 ? Theme.danger : value < 70 ? Theme.amber : Theme.green } }
                        MarvinButton { text: "ⓘ"; Accessible.name: "Подробности оснащения"
                            onClicked: deck.selectedSlot = deck.selectedSlot === moduleRow.info.slot ? "" : moduleRow.info.slot }
                    }
                    Txt { Layout.fillWidth: true; visible: !!text; color: Theme.muted; size: 13
                        text: [moduleRow.info.mount, moduleRow.info.blueprint,
                            moduleRow.info.level != null ? "Ур. " + moduleRow.info.level : "", moduleRow.info.effect].filter(Boolean).join("  ·  ") }
                    Txt { Layout.fillWidth: true; visible: deck.selectedSlot === moduleRow.info.slot; color: Theme.muted; size: 12
                        text: [moduleRow.info.slot, moduleRow.info.symbol, moduleRow.info.blueprint_id, moduleRow.info.effect_id].filter(Boolean).join("  ·  ") }
                }
            }
        }
    }
}
