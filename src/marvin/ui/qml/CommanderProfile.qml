import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: profileView
    objectName: "section-commander"
    required property var profile
    readonly property var ranks: (profile.cards || []).filter(row => row.kind === "rank")
    readonly property var stats: (profile.cards || []).filter(row => row.kind === "stat")
    readonly property int columns: width >= 900 ? 3 : width >= 560 ? 2 : 1
    readonly property var statIcons: ({
        Total_Hyperspace_Distance: "rocket-launch", Systems_Visited: "planet",
        Greatest_Distance_From_Start: "flag", Goods_Sold: "package",
        Bounties_Claimed: "crosshair", Mining_Profits: "coins"
    })
    spacing: 14

    component SectionHeader: RowLayout {
        required property string glyph
        required property string title
        property string caption: ""
        Layout.fillWidth: true
        spacing: 9
        Glyph { symbol: parent.glyph; color: Theme.amber }
        Txt { text: parent.title; strong: true; size: 18; Layout.fillWidth: true }
        Txt { text: parent.caption; visible: !!text; size: 13; color: Theme.muted }
    }

    Card {
        Layout.fillWidth: true
        pad: 16
        SectionHeader {
            glyph: "shield"; title: qsTranslate("CommanderProfile", "Commander ranks")
            caption: profileView.profile.title === qsTranslate("CommanderProfile", "Commander data") ? "" : profileView.profile.title || ""
        }
        Txt {
            visible: !profileView.ranks.length; Layout.fillWidth: true; size: 13; color: Theme.muted
            text: qsTranslate("CommanderProfile", "No ranks in the Journal yet")
        }
        GridLayout {
            visible: profileView.ranks.length > 0
            Layout.fillWidth: true; columns: profileView.columns; uniformCellWidths: true
            rowSpacing: 8; columnSpacing: 8
            Repeater {
                model: profileView.ranks
                delegate: Card {
                    id: rank
                    required property var modelData
                    readonly property var reading: modelData.progress
                    readonly property bool measured: typeof reading === "number" && reading >= 0 && reading <= 100
                    readonly property string faction: modelData.category === "Empire" ? "empire" :
                                                      modelData.category === "Federation" ? "federation" : ""
                    Layout.fillWidth: true; pad: 12; spacing: 8; color: Theme.bg
                    RowLayout {
                        Layout.fillWidth: true; spacing: 10
                        Item {
                            Layout.preferredWidth: 44; Layout.preferredHeight: 40
                            Image {
                                anchors.fill: parent; visible: !!rank.faction
                                source: visible ? "ranks/" + rank.faction + ".png" : ""
                                fillMode: Image.PreserveAspectFit; mipmap: true
                                Accessible.name: qsTranslate("CommanderProfile", "Organisation emblem ") + rank.modelData.label
                                Accessible.role: Accessible.Graphic
                            }
                            Glyph {
                                anchors.centerIn: parent; visible: !rank.faction
                                width: rank.modelData.glyph ? 43 : 27; height: width
                                symbol: rank.modelData.glyph || ({
                                    Soldier: "crosshair", Exobiologist: "magnifying-glass",
                                    Combat: "shield", Trade: "package", Explore: "planet", CQC: "crosshair"
                                })[rank.modelData.category] || "flag"
                                color: rank.modelData.glyph ? Theme.amber : Theme.muted
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Txt { Layout.fillWidth: true; text: rank.modelData.label; size: 13; color: Theme.muted }
                            Txt { Layout.fillWidth: true; text: rank.modelData.detail; size: 18; strong: true }
                        }
                    }
                    RowLayout {
                        visible: rank.measured; Layout.fillWidth: true; spacing: 9
                        Bar { Layout.fillWidth: true; implicitHeight: 6; value: rank.measured ? rank.reading : 0; ink: Theme.amber }
                        Txt { text: rank.measured ? rank.modelData.foot : ""; size: 13; strong: true }
                    }
                    Txt {
                        Layout.fillWidth: true; visible: !rank.measured; size: 12; color: Theme.muted
                        text: qsTranslate("CommanderProfile", "Progress unknown")
                    }
                }
            }
        }
    }

    Card {
        Layout.fillWidth: true; pad: 16
        SectionHeader { glyph: "gauge"; title: qsTranslate("CommanderProfile", "Pilot statistics") }
        Txt {
            Layout.fillWidth: true; visible: !profileView.stats.length; size: 13; color: Theme.muted
            text: qsTranslate("CommanderProfile", "No pilot statistics in the Journal yet")
        }
        GridLayout {
            visible: profileView.stats.length > 0
            Layout.fillWidth: true; columns: profileView.columns; uniformCellWidths: true
            rowSpacing: 8; columnSpacing: 8
            Repeater {
                model: profileView.stats
                delegate: Card {
                    id: stat
                    required property var modelData
                    Layout.fillWidth: true; pad: 12; color: Theme.bg
                    RowLayout {
                        Layout.fillWidth: true; spacing: 10
                        Tile { glyph: profileView.statIcons[stat.modelData.category] || "gauge"; ink: Theme.blue }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Txt { Layout.fillWidth: true; text: stat.modelData.label; size: 13; color: Theme.muted }
                            Txt { Layout.fillWidth: true; text: stat.modelData.detail; size: 23; strong: true }
                        }
                    }
                }
            }
        }
    }
}
