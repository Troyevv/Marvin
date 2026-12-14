import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: deck
    objectName: "shipEquipment"
    required property var groups
    property string expandedGroup: qsTranslate("ShipEquipment", "Core Internal")
    property string selectedSlot: ""
    readonly property bool stacked: width < 760
    readonly property int conditionWidth: Math.round(Math.min(240, Math.max(152, width * .21)))
    spacing: 8
    SectionTitle { title: qsTranslate("ShipEquipment", "Outfitting"); glyph: "circuitry"; Layout.fillWidth: true }
    Txt { visible: !deck.groups.length; text: qsTranslate("ShipEquipment", "No loadout observed yet"); color: Theme.muted }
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
                    objectName: "equipmentGroup-" + group.modelData.title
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
                    GridLayout {
                        Layout.fillWidth: true
                        columns: deck.stacked ? 2 : 3
                        columnSpacing: 12; rowSpacing: 5
                        RowLayout {
                            Layout.row: 0; Layout.column: 0
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            spacing: 7
                            Badge { visible: !!moduleRow.info.rating; text: moduleRow.info.rating || ""; ink: Theme.blue }
                            Txt {
                                Layout.fillWidth: true; Layout.minimumWidth: 0
                                strong: true; text: moduleRow.info.title; size: 15
                                wrapMode: Text.Wrap
                            }
                        }
                        ColumnLayout {
                            Layout.row: deck.stacked ? 1 : 0
                            Layout.column: deck.stacked ? 0 : 1
                            Layout.columnSpan: deck.stacked ? 2 : 1
                            Layout.fillWidth: deck.stacked
                            Layout.minimumWidth: deck.stacked ? 0 : deck.conditionWidth
                            Layout.preferredWidth: deck.conditionWidth
                            Layout.maximumWidth: deck.stacked ? Infinity : deck.conditionWidth
                            spacing: 2
                            visible: typeof moduleRow.info.health === "number"
                            Txt {
                                Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
                                text: Math.round(moduleRow.info.health || 0) + " %"; size: 12; color: Theme.muted
                            }
                            Bar {
                                objectName: "equipmentHealthBar"
                                Layout.fillWidth: true; value: moduleRow.info.health || 0
                                ink: value < 30 ? Theme.danger : value < 70 ? Theme.amber : Theme.green
                            }
                        }
                        MarvinButton {
                            Layout.row: 0; Layout.column: deck.stacked ? 1 : 2
                            text: "ⓘ"; Accessible.name: qsTranslate("ShipEquipment", "Outfitting details")
                            onClicked: deck.selectedSlot = deck.selectedSlot === moduleRow.info.slot ? "" : moduleRow.info.slot
                        }
                    }
                    Txt { Layout.fillWidth: true; visible: !!text; color: Theme.muted; size: 13
                        text: [moduleRow.info.mount, moduleRow.info.blueprint,
                            moduleRow.info.level != null ? qsTranslate("ShipEquipment", "Grade ") + moduleRow.info.level : "", moduleRow.info.effect].filter(Boolean).join("  ·  ") }
                    Txt { Layout.fillWidth: true; visible: deck.selectedSlot === moduleRow.info.slot; color: Theme.muted; size: 12
                        text: [moduleRow.info.slot, moduleRow.info.symbol, moduleRow.info.blueprint_id, moduleRow.info.effect_id].filter(Boolean).join("  ·  ") }
                }
            }
        }
    }
}
