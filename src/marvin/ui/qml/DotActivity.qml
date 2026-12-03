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
            text: "Фоновая активность"
            size: 21
            strong: true
            Layout.fillWidth: true
        }
        MarvinButton {
            text: "Запросы"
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
                    name: "Последнее событие",
                    summary: activity.latest.summary || "Наблюдений пока нет",
                    at: activity.latest.observed_at
                },
                {
                    icon: "book-open",
                    name: "Публикация брифинга",
                    summary: activity.posted.id ? "Сводка сохранена" : "Публикаций пока нет",
                    at: activity.posted.received
                },
                {
                    icon: "chat-text",
                    name: "Удалённое уведомление",
                    summary: activity.snapshot.last_displayed ? "Показ подтверждён" : "Показ пока не подтверждён",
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
