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
    readonly property var categories: S.labels(meta?.categories.value)
    property bool allCategories: false
    SteamCover {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        hero: true
        implicitHeight: Math.max(!url ? 124 : steam.compact ? 180 : steam.showAchievements ? 198 : 248, titleBox.implicitHeight + 40)
        large: steam.artFor(steam.gameKey, "game")
        url: detailPage.meta?.cover_url.value || ""
        ColumnLayout {
            id: titleBox
            anchors.left: parent.left
            width: steam.compact ? parent.width - 36 : parent.width * .52
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: steam.compact ? 18 : 30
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
                size: steam.compact ? 25 : 40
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
        visible: !steam.showAchievements
        columns: steam.compact ? 1 : 3
        columnSpacing: 10
        rowSpacing: 10
        SteamMetric {
            heading: "Всего в Steam"
            value: S.lifetime(detailPage.lib?.lifetime_minutes.value)
            note: detailPage.lib?.last_played_at.value ? "Последний запуск · " + S.stamp(detailPage.lib.last_played_at.value) : ""
        }
        SteamMetric {
            heading: "Текущая сессия"
            icon: "play"
            value: steam.activeTime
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
            border.width: 0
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
                text: !steam.profile.activity ? "Локальное наблюдение отключено" : steam.pending.sessions && !steam.dataSet.sessions ? "Читаем сессии…" : S.source(steam.dataSet.sessions?.sources) || steam.dataSet.sessions?.error || (steam.sessions.length ? "" : "За год нет доступных сессий")
            }
            Repeater {
                model: steam.sessions.slice(0, 3)
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    SteamNote {
                        text: S.stamp(modelData.started_at.value) + " — " + (modelData.ended_at.value ? S.stamp(modelData.ended_at.value) : modelData.state === "running" ? steam.live ? "в игре" : "нет свежих данных" : "прервана")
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
            border.width: 0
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
            RowLayout {
                Layout.fillWidth: true
                SteamTitle {
                    size: 23
                    color: Theme.blue
                    visible: detailPage.ach?.total.value > 0
                    text: (detailPage.ach?.unlocked.value ?? "—") + " из " + (detailPage.ach?.total.value ?? "—")
                }
                Txt {
                    visible: achievementProgress.known
                    text: visible ? Math.floor(100 * achievementProgress.earned / achievementProgress.total) + " %" : ""
                    strong: true
                    color: Theme.blue
                }
            }
            SteamProgress {
                id: achievementProgress
                earned: detailPage.ach?.unlocked.value
                total: detailPage.ach?.total.value
                implicitHeight: 7
            }
            SteamNote {
                text: !detailPage.lib ? "Личный прогресс доступен для игр из библиотеки." : detailPage.ach?.total.value === 0 ? "В каталоге нет достижений" : detailPage.ach?.unlocked.value == null ? S.status(steam.dataSet.game?.sources?.slice(-2)) : ""
            }
            GridLayout {
                objectName: "steamAchievements"
                Layout.fillWidth: true
                columns: steam.showAchievements ? Math.max(1, Math.min(4, Math.floor(steam.width / 360))) : 1
                uniformCellWidths: true
                columnSpacing: 14
                rowSpacing: steam.showAchievements ? 12 : 5
                Repeater {
                    model: (detailPage.ach?.items || []).slice(0, steam.showAchievements ? undefined : 2)
                    Rectangle {
                        id: award
                        required property var modelData
                        readonly property var unlocked: modelData.unlocked.value
                        readonly property color ink: unlocked ? Theme.blue : Theme.muted
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumWidth: 0
                        implicitHeight: awardInfo.implicitHeight + (steam.showAchievements ? 26 : 6)
                        radius: 9
                        color: !steam.showAchievements ? "transparent" : unlocked ? Theme.selected : Qt.alpha(Theme.bg, .55)
                        RowLayout {
                            id: awardInfo
                            x: steam.showAchievements ? 12 : 0
                            width: Math.max(0, parent.width - x * 2)
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 12
                            Glyph {
                                symbol: award.unlocked ? "check-circle" : award.unlocked === false ? "lock-simple" : "circle"
                                color: award.ink
                                implicitWidth: steam.showAchievements ? 28 : 21
                                implicitHeight: implicitWidth
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                SteamTitle {
                                    text: award.modelData.name.value || (award.modelData.hidden.value ? "Скрытое достижение" : "Без названия")
                                    size: 16
                                }
                                SteamNote {
                                    text: steam.showAchievements ? award.modelData.description.value || "" : ""
                                }
                                SteamNote {
                                    size: 13
                                    color: award.ink
                                    text: award.unlocked == null ? "Прогресс недоступен" : award.unlocked ? (award.modelData.unlocked_at.value ? "Получено · " + S.stamp(award.modelData.unlocked_at.value) : "Получено") : "Ещё не открыто"
                                }
                            }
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
        border.width: 0
        Layout.fillWidth: true
        pad: 14
        GridLayout {
            columns: steam.wide ? 2 : 1
            Layout.fillWidth: true
            columnSpacing: 24
            rowSpacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 800
                spacing: 10
                SteamTitle {
                    text: "Витрина Steam"
                }
                Flow {
                    id: tags
                    Layout.fillWidth: true
                    visible: detailPage.categories.length > 0
                    readonly property int limit: steam.compact ? 2 : steam.wide ? 5 : 3
                    spacing: 7
                    Repeater {
                        model: detailPage.allCategories ? detailPage.categories : detailPage.categories.slice(0, tags.limit)
                        Rectangle {
                            required property string modelData
                            height: tagLabel.implicitHeight + 10
                            width: Math.min(tags.width, tagLabel.implicitWidth + 20)
                            color: Theme.raised
                            radius: 7
                            Txt {
                                id: tagLabel
                                anchors.centerIn: parent
                                width: Math.max(0, parent.width - 20)
                                text: parent.modelData
                                size: 13
                            }
                        }
                    }
                    SteamButton {
                        objectName: "steamCategories"
                        visible: detailPage.categories.length > tags.limit
                        text: detailPage.allCategories ? "Свернуть" : "Ещё " + (detailPage.categories.length - tags.limit)
                        variant: "link"
                        onClicked: detailPage.allCategories = !detailPage.allCategories
                    }
                }
                SteamNote {
                    text: !steam.profile.store ? "Витрина отключена" : S.status(steam.dataSet.game?.sources?.slice(detailPage.lib ? 1 : 0).filter(s => s.source === "steam_store"))
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 430
                spacing: 12
                Flow {
                    visible: !!steam.profile.store
                    Layout.fillWidth: true
                    spacing: 12
                    Txt {
                        visible: !!steam.game.price?.value?.discount_pct && !!steam.game.price?.value?.reference
                        font.strikeout: true
                        text: S.money(steam.game.price?.value?.reference)
                        color: Theme.muted
                        size: 17
                    }
                    Txt {
                        size: 22
                        color: steam.game.price?.value?.discount_pct ? Theme.green : Theme.text
                        strong: true
                        text: S.priceLabel(steam.game)
                    }
                    Badge {
                        visible: !!steam.game.price?.value?.discount_pct
                        text: "−" + (steam.game.price?.value?.discount_pct || 0) + " %"
                        ink: Theme.green
                    }
                    Txt {
                        objectName: "steamGameEstimate"
                        text: S.estimate(steam.game, steam.dataSet.game?.display_fx, steam.clock)
                        color: Theme.muted
                    }
                }
                SteamNote {
                    objectName: "steamGamePriceFreshness"
                    visible: !!steam.profile.store
                    text: S.priceFreshness(steam.game, steam.dataSet.game?.panel?.prices?.[steam.gameKey], false)
                }
                SteamNote {
                    text: steam.game.price?.value ? steam.rateIssue : ""
                }
                SteamNote {
                    text: steam.profile.store && steam.game.metadata?.availability?.value === "released_unknown_price" ? "Steam не указал цену для выбранного региона." : ""
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 7
                    SteamButton {
                        text: "В Steam"
                        variant: "primary"
                        glyph: "arrow-square-out"
                        onClicked: steam.openSteam(detailPage.appId)
                    }
                    SteamButton {
                        visible: !!steam.profile.store
                        text: steam.primaryBusy ? "Проверяем цену…" : "Обновить цену"
                        enabled: !steam.primaryBusy && !steam.pending.save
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
        }
    }
    SteamHistory {
        id: history
        visible: steam.gameKey === steam.wishKey && !!steam.profile.store
    }
}
