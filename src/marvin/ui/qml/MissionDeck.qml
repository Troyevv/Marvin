import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: deck
    required property var missions
    required property double displayTime
    function remaining(mission) {
        if (mission.historical) return mission.remaining ? qsTranslate("MissionDeck", "At observation · ") + mission.remaining : mission.deadline || ""
        const minutes = Math.ceil((Date.parse(mission.expiry) - displayTime)/60000)
        if (!Number.isFinite(minutes)) return ""
        if (minutes <= 0) return qsTranslate("MissionDeck", "Expired")
        return qsTranslate("MissionDeck", "Remaining ") + (minutes >= 60 ? Math.floor(minutes/60) + qsTranslate("MissionDeck", " h ") : "") + (minutes % 60) + qsTranslate("MissionDeck", " min")
    }
    SectionTitle { title: qsTranslate("MissionDeck", "Active missions"); glyph: "flag"; Layout.fillWidth: true }
    Txt { visible: !deck.missions.length; color: Theme.muted; text: qsTranslate("MissionDeck", "No active missions observed in available Journal") }
    GridLayout {
        Layout.fillWidth: true; columns: deck.width > 750 ? 2 : 1; uniformCellWidths: true; columnSpacing: 10; rowSpacing: 10
        Repeater {
            model: deck.missions
            Card {
                id: contract
                required property var modelData
                readonly property color accent: modelData.status === qsTranslate("MissionDeck", "Ready to turn in") ? Theme.green :
                    modelData.icon === "crosshair" ? Theme.amber : Theme.blue
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; pad: 14; spacing: 8
                border.color: Qt.tint(Theme.border, Qt.rgba(accent.r,accent.g,accent.b,.25))
                RowLayout {
                    Layout.fillWidth: true
                    Tile { glyph: contract.modelData.icon; ink: contract.accent; implicitWidth: 38; implicitHeight: 38 }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 2
                        Txt { text: contract.modelData.category.toUpperCase(); font.letterSpacing: .8; size: 11; color: contract.accent }
                        Txt { text: contract.modelData.title; strong: true; size: 17; Layout.fillWidth: true }
                    }
                    Badge { text: contract.modelData.status; ink: contract.accent }
                }
                Txt { text: contract.modelData.goal || ""; visible: !!text; Layout.fillWidth: true; color: Theme.muted }
                RowLayout { visible: !!(contract.modelData.system || contract.modelData.station)
                    Glyph { symbol: "planet"; color: Theme.blue; implicitWidth: 15; implicitHeight: 15 }
                    Txt { Layout.fillWidth: true; text: [contract.modelData.system, contract.modelData.station].filter(Boolean).join(" · ") } }
                RowLayout { visible: contract.modelData.percent != null; Layout.fillWidth: true
                    Bar { Layout.fillWidth: true; value: contract.modelData.percent || 0; ink: contract.accent }
                    Txt { text: contract.modelData.progress || ""; size: 13; strong: true } }
                RowLayout { visible: !!(contract.modelData.deadline || contract.modelData.reward); Layout.fillWidth: true
                    Glyph { visible: !!contract.modelData.deadline; symbol: "timer"; implicitWidth: 16; implicitHeight: 16 }
                    Txt { Layout.fillWidth: true; size: 13; color: Theme.muted
                        text: deck.remaining(contract.modelData) }
                    Glyph { visible: !!contract.modelData.reward; symbol: "coins"; color: Theme.amber; implicitWidth: 16; implicitHeight: 16 }
                    Txt { text: contract.modelData.reward || ""; color: Theme.amber; strong: true; size: 14 }
                }
            }
        }
    }
}
