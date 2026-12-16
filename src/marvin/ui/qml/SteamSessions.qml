import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    objectName: "steamSessions"
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Ваше игровое время"
            size: steam.compact ? 21 : 28
        }
        Choice {
            objectName: "steamPeriod"
            model: ["7 дней", "14 дней", "30 дней", "90 дней"]
            currentIndex: [7, 14, 30, 90].indexOf(steam.days)
            onActivated: i => {
                steam.days = [7, 14, 30, 90][i];
                steam.activity();
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        SteamNote {
            text: steam.activityKey ? steam.caption(steam.activityKey) : "Этот компьютер · только подтверждённые интервалы"
        }
        SteamButton {
            visible: !!steam.activityKey
            text: "Все игры"
            variant: "link"
            onClicked: {
                steam.activityKey = "";
                steam.activity();
            }
        }
    }
    SteamState {
        section: "sessions"
        flag: "activity"
        emptyText: "Нет сессий в выбранном периоде"
    }
    Card {
        border.width: 0
        visible: !!steam.current
        Layout.fillWidth: true
        pad: 14
        RowLayout {
            Layout.fillWidth: true
            spacing: 16
            SteamCover {
                implicitWidth: steam.compact ? 72 : 172
                implicitHeight: steam.compact ? 36 : 81
                url: steam.label(steam.current?.game_key || "").cover || ""
            }
            ColumnLayout {
                Layout.fillWidth: true
                SteamNote {
                    text: "●  Сейчас в игре"
                    color: Theme.green
                }
                SteamTitle {
                    size: steam.compact ? 16 : 24
                    text: steam.current ? steam.caption(steam.current.game_key) : ""
                }
            }
            Txt {
                text: S.time(steam.current?.observed_seconds)
                strong: true
                size: steam.compact ? 17 : 28
                color: Theme.green
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.compact ? 1 : 3
        columnSpacing: 10
        rowSpacing: 10
        SteamMetric {
            heading: "Наблюдаемое время"
            value: S.time(steam.stats?.observed_seconds)
        }
        SteamMetric {
            heading: "Начатые сессии"
            icon: "list-checks"
            value: String(steam.stats?.session_count ?? "Нет данных")
        }
        SteamMetric {
            heading: "Больше всего времени"
            icon: "play"
            readonly property var topGame: steam.stats?.top_games?.[0]
            value: topGame?.observed_seconds ? steam.caption(topGame.game_key, "stats") : "Нет данных"
            note: topGame?.observed_seconds ? S.time(topGame.observed_seconds) : ""
        }
    }
    SteamDays {}
    Card {
        border.width: 0
        Layout.fillWidth: true
        visible: steam.sessions.length > 0
        pad: 10
        spacing: 4
        SteamTitle {
            text: "История сессий"
        }
        Repeater {
            model: steam.sessions
            SteamRow {
                required property var modelData
                readonly property var item: modelData
                Accessible.name: steam.caption(item.game_key)
                onClicked: steam.openGame(item.game_key)
                SteamCover {
                    visible: !steam.compact
                    url: steam.label(item.game_key).cover || ""
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    SteamTitle {
                        size: 17
                        text: steam.caption(item.game_key)
                    }
                    SteamNote {
                        text: S.stamp(item.started_at.value) + " — " + (item.ended_at.value ? S.stamp(item.ended_at.value) : item.state === "running" ? steam.live ? "в игре" : "нет свежих данных" : "конец неизвестен")
                    }
                    SteamNote {
                        color: item.state === "running" && steam.live ? Theme.green : Theme.muted
                        text: ({
                                running: steam.live ? "Идёт" : "Последняя известная сессия",
                                interrupted: "Прервана",
                                completed: "Завершена"
                            })[item.state] + (item.coverage_gaps.length ? " · Пропуски: " + item.coverage_gaps.map(g => S.stamp(g.from) + " — " + S.stamp(g.to)).join(", ") : "")
                    }
                }
                Txt {
                    strong: true
                    text: S.time(item.observed_seconds)
                }
                Glyph {
                    symbol: "caret-right"
                }
            }
        }
        SteamButton {
            visible: !!steam.dataSet.sessions?.next_cursor
            enabled: !steam.pending.sessions
            text: "Более ранние сессии"
            onClicked: steam.activity(true)
        }
    }
}
