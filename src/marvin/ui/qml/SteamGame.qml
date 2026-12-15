import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: detailPage
    objectName: "steamGame"
    spacing: 12
    readonly property var meta: steam.game.metadata
    readonly property var lib: steam.game.library
    readonly property var ach: steam.game.achievements
    readonly property var finding: steam.findings.find(f => f.app_id === detailPage.appId && f.source === "steam")
    readonly property double appId: Number(steam.gameKey.slice(6))
    SteamCover {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        hero: true
        implicitHeight: Math.max(190, titleBox.implicitHeight + 36)
        url: detailPage.meta?.cover_url.value || ""
        ColumnLayout {
            id: titleBox
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: 18
            spacing: 7
            SteamButton {
                text: "К разделу «" + S.tabs[steam.tab] + "»"
                variant: "link"
                glyph: "caret-left"
                onClicked: steam.back()
            }
            SteamNote {
                text: detailPage.lib ? "В библиотеке" + (detailPage.lib.installed.value == null ? "" : detailPage.lib.installed.value ? " · Установлена" : " · Не установлена") : ""
            }
            SteamTitle {
                text: detailPage.meta ? S.title(detailPage.meta) : "Игра Steam · " + detailPage.appId
                size: steam.compact ? 24 : 32
            }
            SteamNote {
                text: S.tags(detailPage.meta?.genres.value)
            }
            Badge {
                visible: !!steam.current
                text: "●  Сейчас в игре"
                ink: Theme.green
            }
        }
    }
    SteamNote {
        text: steam.pending.game ? "Читаем карточку…" : steam.dataSet.game?.error || ""
        color: Theme.amber
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.compact ? 1 : 3
        columnSpacing: 10
        rowSpacing: 10
        SteamMetric {
            heading: "Всего в Steam"
            value: S.lifetime(detailPage.lib?.lifetime_minutes.value)
            note: "За всё время"
        }
        SteamMetric {
            heading: "Текущая сессия"
            icon: "play"
            value: steam.current ? S.time(steam.current.observed_seconds) : steam.status.activity?.[0]?.state === "fresh" ? "Нет активной игры" : "Нет данных"
            ink: steam.current ? Theme.green : Theme.text
        }
        SteamMetric {
            heading: "Последняя завершённая"
            value: S.time(steam.last?.observed_seconds)
            note: steam.last ? S.stamp(steam.last.ended_at.value) : ""
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.wide && !steam.showAchievements ? 2 : 1
        columnSpacing: 12
        rowSpacing: 12
        Card {
            visible: !steam.showAchievements
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
            pad: 14
            RowLayout {
                Layout.fillWidth: true
                SteamTitle {
                    text: "Недавние сессии"
                }
                SteamButton {
                    text: "Вся история"
                    variant: "link"
                    onClicked: {
                        steam.tab = 3;
                        steam.detail = "";
                        steam.activityKey = steam.gameKey;
                        steam.days = 90;
                        steam.scrollTop();
                        steam.activity();
                    }
                }
            }
            SteamNote {
                text: steam.sessions.length ? "" : "За год нет доступных сессий"
            }
            Repeater {
                model: steam.sessions.slice(0, 3)
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    SteamNote {
                        text: S.stamp(modelData.started_at.value) + " — " + (modelData.ended_at.value ? S.stamp(modelData.ended_at.value) : modelData.state === "running" ? "в игре" : "прервана")
                    }
                    Txt {
                        text: S.time(modelData.observed_seconds)
                        strong: true
                    }
                }
            }
            SteamButton {
                visible: !!detailPage.finding
                text: "Открыть находку Dot"
                variant: "link"
                onClicked: panel.messageDetails(detailPage.finding.report_message_id)
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
            pad: 14
            RowLayout {
                Layout.fillWidth: true
                SteamTitle {
                    text: "Достижения Steam"
                }
                SteamButton {
                    visible: !!detailPage.ach?.items.length
                    text: steam.showAchievements ? "Свернуть" : "Все " + (detailPage.ach?.total.value ?? "")
                    variant: "link"
                    onClicked: steam.showAchievements = !steam.showAchievements
                }
            }
            SteamTitle {
                size: 21
                color: Theme.blue
                text: (detailPage.ach?.unlocked.value ?? "—") + " из " + (detailPage.ach?.total.value ?? "—")
            }
            Rectangle {
                visible: !!detailPage.ach?.total.value && detailPage.ach?.unlocked.value != null
                Layout.fillWidth: true
                height: 6
                radius: 3
                color: Theme.raised
                Rectangle {
                    height: 6
                    radius: 3
                    color: Theme.blue
                    width: parent.width * (detailPage.ach?.unlocked.value || 0) / (detailPage.ach?.total.value || 1)
                }
            }
            SteamNote {
                text: !detailPage.lib ? "Личный прогресс доступен для игр из библиотеки." : detailPage.ach?.total.value === 0 ? "В каталоге нет достижений" : detailPage.ach?.unlocked.value == null ? S.status(steam.dataSet.game?.sources?.slice(-2)) : ""
            }
            Repeater {
                model: (detailPage.ach?.items || []).slice(0, steam.showAchievements ? undefined : 2)
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Glyph {
                        symbol: modelData.unlocked.value ? "check-circle" : modelData.unlocked.value === false ? "lock-simple" : "circle"
                        color: modelData.unlocked.value ? Theme.blue : Theme.muted
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        SteamTitle {
                            text: modelData.name.value || (modelData.hidden.value ? "Скрытое достижение" : "Без названия")
                            size: 15
                        }
                        SteamNote {
                            text: steam.showAchievements ? modelData.description.value || "" : ""
                        }
                        SteamNote {
                            text: modelData.unlocked.value == null ? "Прогресс недоступен" : modelData.unlocked.value ? (modelData.unlocked_at.value ? "Получено · " + S.stamp(modelData.unlocked_at.value) : "Получено") : "Ещё не открыто"
                        }
                    }
                }
            }
            SteamButton {
                visible: steam.showAchievements && !!detailPage.ach?.next_cursor
                enabled: !steam.pending.game
                text: "Ещё достижения"
                onClicked: steam.gamePage(true)
            }
            SteamButton {
                visible: !!detailPage.lib
                enabled: !steam.busy
                text: "Обновить достижения"
                glyph: "arrows-clockwise"
                onClicked: steam.sync("achievements", detailPage.appId)
            }
        }
    }
    Card {
        Layout.fillWidth: true
        pad: 14
        SteamTitle {
            text: "Витрина Steam"
        }
        SteamNote {
            text: S.tags(detailPage.meta?.categories.value)
        }
        SteamNote {
            text: steam.game.price?.value ? S.priceLabel(steam.game) + "   " + S.estimate(steam.game, steam.dataSet.game?.display_fx, steam.clock) : S.priceLabel(steam.game)
        }
        SteamNote {
            text: !steam.profile.store ? "Витрина отключена" : S.status(steam.dataSet.game?.sources?.slice(detailPage.lib ? 1 : 0).filter(s => s.source === "steam_store"))
        }
        Flow {
            Layout.fillWidth: true
            spacing: 7
            SteamButton {
                text: "В Steam"
                glyph: "arrow-square-out"
                onClicked: steam.open("https://store.steampowered.com/app/" + detailPage.appId + "/")
            }
            SteamButton {
                visible: !!steam.profile.store
                text: "Обновить витрину"
                enabled: !steam.busy
                onClicked: steam.sync("store", detailPage.appId)
            }
            SteamButton {
                visible: !!steam.profile.store && !!steam.game.price?.value
                text: "История цены"
                variant: "link"
                onClicked: {
                    steam.selectWish(steam.gameKey);
                }
            }
        }
    }
    SteamHistory {
        id: history
        visible: steam.gameKey === steam.wishKey && !!steam.profile.store
    }
}
