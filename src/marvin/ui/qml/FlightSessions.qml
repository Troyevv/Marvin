import QtQuick
import QtQuick.Layouts

Card {
    id: deck
    required property var activity
    required property var rows
    readonly property real maximum: Math.max(1, ...rows.map(row => row.seconds || 0))
    SectionTitle { title: qsTranslate("FlightSessions", "Game sessions"); glyph: "timer"; Layout.fillWidth: true
        subtitle: qsTranslate("FlightSessions", "From game observations · ≥ marks sessions with unconfirmed boundaries · local time") }
    ColumnLayout {
        visible: deck.activity.length >= 2; Layout.fillWidth: true; spacing: 3
        Txt { text: qsTranslate("FlightSessions", "Jump activity"); size: 14; strong: true }
        RowLayout {
            Layout.fillWidth: true; Layout.preferredHeight: 54; spacing: 4
            Repeater {
                model: deck.activity
                Rectangle {
                    required property var modelData
                    Layout.fillWidth: true; Layout.alignment: Qt.AlignBottom
                    Layout.preferredHeight: Math.max(2, 51 * modelData.jumps / Math.max(1,...deck.activity.map(bin => bin.jumps)))
                    color: Theme.blue; radius: 2; Accessible.name: modelData.label + " · " + modelData.jumps
                    Txt { anchors.centerIn: parent; text: modelData.jumps; visible: parent.height >= 20 && parent.width >= 20; color: Theme.bg; size: 12; strong: true }
                }
            }
        }
        RowLayout {
            Txt { text: deck.activity[0]?.label || ""; color: Theme.muted; size: 12 }
            Item { Layout.fillWidth: true }
            Txt { text: deck.activity[deck.activity.length-1]?.label || ""; color: Theme.muted; size: 12 }
        }
    }
    Txt { visible: !deck.rows.length; text: qsTranslate("FlightSessions", "No archived sessions in this period"); color: Theme.muted }
    Repeater {
        model: deck.rows
        ColumnLayout {
            id: flight
            required property var modelData
            Layout.fillWidth: true; spacing: 4
            RowLayout {
                Layout.fillWidth: true
                Glyph { symbol: "clock"; color: Theme.blue }
                Txt { text: flight.modelData.start || qsTranslate("FlightSessions", "Start unknown"); Layout.fillWidth: true; strong: true }
                Badge { text: flight.modelData.duration; ink: Theme.blue }
            }
            Bar { visible: typeof flight.modelData.seconds === "number"; Layout.fillWidth: true; value: 100*(flight.modelData.seconds || 0)/deck.maximum }
            RowLayout { Layout.fillWidth: true
                Glyph { symbol: "rocket-launch"; implicitWidth: 15; implicitHeight: 15 }
                Txt { text: qsTranslate("FlightSessions", "Jumps ") + flight.modelData.jumps; color: Theme.muted; size: 13 }
                Item { Layout.fillWidth: true }
                Glyph { symbol: "coins"; implicitWidth: 15; implicitHeight: 15 }
                Txt { text: flight.modelData.income === "—" ? qsTranslate("FlightSessions", "No credit data") :
                      flight.modelData.credit_basis + "  " + flight.modelData.income; color: Theme.muted; size: 13 }
            }
        }
    }
}
