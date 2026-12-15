import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: overview
    objectName: "steamOverview"
    spacing: 12
    readonly property var recent: steam.dataSet.library?.data?.[0]?.metadata
    readonly property var lead: steam.findings.find(f => f.state === "new" && f.source === "steam" && "steam:" + f.app_id === hero)
    readonly property var firstWish: steam.dataSet.wishes?.data?.[0]?.metadata
    readonly property var hero: steam.current?.game_key || recent?.game_key || firstWish?.game_key || ""
    readonly property var discounts: (steam.dataSet.wishes?.data || []).filter(w => w.price.value?.discount_pct > 0).slice(0, 3)
    readonly property var issues: ["library", "activity", "wishlist", "news"].filter(k => steam.profile[k] && steam.status[k]?.some(s => s.state !== "fresh"))
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: steam.compact ? "Steam" : "Обзор Steam"
            size: steam.compact ? 19 : 24
        }
        Badge {
            visible: !steam.compact && steam.articles.some(a => !a.read)
            text: "Непрочитано в ленте · " + steam.articles.filter(a => !a.read).length
            ink: Theme.blue
        }
        SteamButton {
            text: "Обновить"
            variant: "link"
            glyph: "arrows-clockwise"
            onClicked: steam.refresh()
        }
    }
    SteamNote {
        text: overview.issues.length ? overview.issues.map(k => ({
                    library: "Библиотека",
                    activity: "Сессии",
                    wishlist: "Желаемое",
                    news: "Новости"
                })[k] + " · " + S.source(steam.status[k])).join(steam.compact ? "\n" : "    ·    ") : ""
        color: Theme.amber
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.wide ? 2 : 1
        columnSpacing: 12
        rowSpacing: 10
        SteamCover {
            hero: true
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: 6
            implicitHeight: Math.max(steam.compact ? 200 : 248, heroContent.implicitHeight + 44)
            url: steam.current ? steam.label(overview.hero).cover || "" : overview.recent?.cover_url?.value || overview.firstWish?.cover_url.value || ""
            ColumnLayout {
                id: heroContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.margins: steam.compact ? 13 : 22
                spacing: 10
                Badge {
                    text: steam.current ? "●  Сейчас в игре" : overview.recent ? "Из библиотеки" : overview.hero ? "В желаемом" : "Начало работы"
                    ink: steam.current ? Theme.green : Theme.blue
                }
                SteamTitle {
                    size: steam.compact ? 23 : 32
                    text: steam.current ? steam.caption(overview.hero) : overview.recent ? S.title(overview.recent) : overview.hero ? S.title(overview.firstWish) : "Ваши игры в Steam"
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: !!overview.lead
                    DotMark {
                        Layout.preferredWidth: 28
                        Layout.preferredHeight: 28
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        SteamTitle {
                            size: 15
                            text: overview.lead?.title || ""
                        }
                        SteamNote {
                            text: overview.lead?.summary || ""
                            maximumLineCount: 3
                            elide: Text.ElideRight
                        }
                    }
                }
                SteamNote {
                    visible: !overview.lead
                    text: steam.current ? "С начала сессии · " + S.time(steam.current.observed_seconds) : overview.recent ? S.tags(overview.recent.genres.value) : "Выберите источники, чтобы получать сведения об играх."
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    SteamButton {
                        visible: !!overview.lead
                        variant: "primary"
                        text: "К находке"
                        onClicked: steam.go(5)
                    }
                    SteamButton {
                        text: overview.hero ? "Карточка игры" : "К настройкам"
                        variant: overview.lead ? "normal" : "primary"
                        glyph: "caret-right"
                        onClicked: overview.hero ? steam.openGame(overview.hero) : steam.go(6)
                    }
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: 4
            Layout.minimumWidth: 0
            pad: 12
            spacing: 6
            RowLayout {
                Layout.fillWidth: true
                SteamTitle {
                    text: "Скидки на желаемое"
                }
                SteamButton {
                    variant: "link"
                    text: "Все цены"
                    onClicked: steam.go(2)
                }
            }
            SteamNote {
                text: S.countries[S.regions.indexOf(steam.profile.country)] + " · " + S.currencies[S.regions.indexOf(steam.profile.country)]
            }
            Repeater {
                model: overview.discounts
                SteamRow {
                    required property var modelData
                    readonly property var entry: modelData
                    Accessible.name: S.title(entry.metadata)
                    onClicked: {
                        steam.wishKey = entry.metadata.game_key;
                        steam.go(2);
                    }
                    SteamCover {
                        implicitWidth: 58
                        implicitHeight: 34
                        url: entry.metadata.cover_url.value || ""
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        SteamTitle {
                            text: S.title(entry.metadata)
                            size: 14
                        }
                        SteamNote {
                            text: "−" + entry.price.value.discount_pct + " %"
                            color: Theme.green
                        }
                    }
                    ColumnLayout {
                        Txt {
                            text: S.priceLabel(entry)
                            strong: true
                            size: 14
                            Layout.alignment: Qt.AlignRight
                        }
                        SteamNote {
                            text: S.estimate(entry, steam.fx, steam.clock)
                            color: Theme.blue
                            horizontalAlignment: Text.AlignRight
                        }
                    }
                }
            }
            SteamNote {
                visible: !overview.discounts.length
                text: !steam.profile.wishlist ? "Список желаемого отключён" : !steam.profile.store ? "Витрина отключена" : !steam.dataSet.wishes?.data ? "Список ещё не получен" : "По доступным ценам скидок не найдено."
            }
            Item {
                Layout.fillHeight: true
            }
            SteamButton {
                text: "Курс и оценка"
                variant: "link"
                glyph: "caret-down"
                onClicked: rate.visible = !rate.visible
            }
            SteamFx {
                id: rate
                visible: false
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.compact ? 1 : 3
        columnSpacing: 10
        rowSpacing: 10
        SteamMetric {
            heading: "Библиотека"
            icon: "stack"
            value: steam.dataSet.library?.panel?.total != null ? String(steam.dataSet.library.panel.total) + " игр" : "Нет данных"
            note: S.status(steam.status.library)
        }
        SteamMetric {
            heading: "За последние " + steam.days + " дн."
            value: S.time(steam.stats?.observed_seconds)
            note: "Подтверждённое время"
        }
        SteamMetric {
            heading: "Текущая сессия"
            icon: "play"
            value: steam.current ? S.time(steam.current.observed_seconds) : steam.status.activity?.[0]?.state === "fresh" ? "Нет активной игры" : "Нет данных"
            note: steam.current ? steam.caption(steam.current.game_key) : ""
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.wide ? 2 : 1
        columnSpacing: 12
        rowSpacing: 10
        SteamDays {
            overview: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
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
                    text: "Значимые обновления"
                }
                SteamButton {
                    text: "Все новости"
                    variant: "link"
                    onClicked: steam.go(4)
                }
            }
            SteamRow {
                id: updateRow
                visible: !!steam.articles.length
                readonly property string articleKey: "steam:" + steam.articles[0]?.app_ids[0]
                onClicked: {
                    steam.newsKey = steam.articles[0].news_id;
                    steam.go(4);
                }
                SteamCover {
                    url: steam.label(updateRow.articleKey, "articles").cover || ""
                }
                SteamTitle {
                    text: steam.articles[0]?.title || ""
                    size: 15
                }
                Glyph {
                    symbol: "caret-right"
                }
            }
            SteamNote {
                text: steam.articles.length ? "" : S.status(steam.status.news)
            }
            SteamNote {
                text: steam.last ? "Последняя завершённая · " + steam.caption(steam.last.game_key) + " · " + S.time(steam.last.observed_seconds) : ""
            }
        }
    }
}
