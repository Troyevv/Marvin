import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

Card {
    id: activity
    required property var snapshot
    required property var controller
    readonly property var latest: (snapshot.events || [])[0] || ({})
    readonly property var posted: (snapshot.history || [])[0] || ({})
    readonly property bool wide: width >= 700
    pad: 18
    RowLayout {
        Layout.fillWidth: true
        DotCompanion {
            activity: shell.dotActivity
            Layout.preferredWidth: 48
            Layout.preferredHeight: 48
        }
        Txt {
            text: qsTranslate("DotActivity", "Background activity")
            size: 21
            strong: true
            Layout.fillWidth: true
        }
        MarvinButton {
            text: qsTranslate("DotActivity", "Requests")
            glyph: "chat-text"
            onClicked: controller.tab = 3
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: activity.wide ? 3 : 1
        columnSpacing: 18
        rowSpacing: 12
        Repeater {
            model: [
                {
                    icon: "pulse",
                    name: qsTranslate("DotActivity", "Last event"),
                    summary: activity.latest.summary || qsTranslate("DotActivity", "No observations yet"),
                    at: activity.latest.observed_at
                },
                {
                    icon: "book-open",
                    name: qsTranslate("DotActivity", "Briefing publication"),
                    summary: activity.posted.id ? qsTranslate("DotActivity", "Summary saved") : qsTranslate("DotActivity", "No publications yet"),
                    at: activity.posted.received
                },
                {
                    icon: "chat-text",
                    name: qsTranslate("DotActivity", "Remote notification"),
                    summary: activity.snapshot.last_displayed ? qsTranslate("DotActivity", "Display confirmed") : qsTranslate("DotActivity", "Display unconfirmed"),
                    at: activity.snapshot.last_displayed
                }
            ]
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                Layout.preferredWidth: 220
                Layout.alignment: Qt.AlignTop
                spacing: 4
                RowLayout {
                    Glyph {
                        symbol: modelData.icon
                        color: Theme.blue
                        implicitWidth: 16
                        implicitHeight: 16
                    }
                    Txt {
                        text: modelData.name
                        color: Theme.muted
                        size: 14
                        Layout.fillWidth: true
                    }
                }
                Txt {
                    text: modelData.summary
                    strong: true
                    size: 16
                    Layout.fillWidth: true
                }
                Txt {
                    visible: !!modelData.at
                    text: modelData.at ? Categories.stamp(modelData.at) : ""
                    size: 13
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
        }
    }
}
