import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: feed
    objectName: "steamNews"
    spacing: 18
    readonly property var lead: steam.selectedNews
    readonly property string key: lead ? "steam:" + lead.app_ids[0] : ""
    property bool filters: false
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Новости ваших игр"
            size: steam.compact ? 22 : 28
        }
        SteamButton {
            text: "Фильтры"
            glyph: "caret-down"
            selected: feed.filters
            onClicked: feed.filters = !feed.filters
        }
    }
    SteamNote {
        text: "Публикации издателей · Непрочитанных в списке " + steam.articles.filter(a => !a.read).length
    }
    Flow {
        visible: feed.filters
        Layout.fillWidth: true
        spacing: 8
        Choice {
            model: ["Все источники", "Библиотека", "Желаемое", "Интересы"]
            currentIndex: steam.scope
            onActivated: i => {
                steam.scope = i;
                steam.articlesPage();
            }
        }
        Choice {
            model: ["Все публикации"].concat(Object.values(S.news))
            currentIndex: Object.keys(S.news).indexOf(steam.newsType) + 1
            onActivated: i => {
                steam.newsType = Object.keys(S.news)[i - 1] || "";
                steam.articlesPage();
            }
        }
        SteamButton {
            text: "Обновить список"
            onClicked: steam.articlesPage()
        }
    }
    SteamState {
        section: "articles"
        flag: "news"
        emptyText: "Нет подходящих новостей"
    }
    Card {
        border.width: 0
        visible: !!feed.lead
        Layout.fillWidth: true
        pad: steam.compact ? 14 : 24
        GridLayout {
            columns: steam.wide ? 2 : 1
            Layout.fillWidth: true
            columnSpacing: 16
            rowSpacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 720
                Layout.minimumWidth: 0
                Layout.margins: 10
                spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Badge {
                        text: S.news[feed.lead?.type] || "Публикация"
                        ink: Theme.blue
                    }
                    SteamNote {
                        text: feed.key ? steam.caption(feed.key, "articles") : ""
                        color: Theme.blue
                        strong: true
                    }
                }
                SteamTitle {
                    text: feed.lead?.title || ""
                    size: steam.compact ? 24 : 34
                }
                SteamNote {
                    text: feed.lead?.excerpt || ""
                    size: 16
                    lineHeight: 1.28
                }
                SteamNote {
                    text: (feed.lead?.publisher || "Steam") + " · " + S.stamp(feed.lead?.published_at.value) + (feed.lead?.read ? "" : "   ·   ●  Не прочитано")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    SteamButton {
                        text: "Открыть публикацию"
                        variant: "primary"
                        glyph: "arrow-square-out"
                        onClicked: {
                            if (steam.open(feed.lead.url) && !feed.lead.read)
                                steam.ask("seen", "seen", {
                                    target: feed.lead.news_id
                                });
                        }
                    }
                    SteamButton {
                        visible: !feed.lead?.read
                        text: "Прочитано"
                        variant: "link"
                        onClicked: steam.ask("seen", "seen", {
                            target: feed.lead.news_id
                        })
                    }
                }
            }
            SteamCover {
                hero: true
                shade: false
                Layout.fillHeight: true
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 420
                Layout.maximumWidth: 520
                visible: steam.wide
                implicitHeight: 240
                large: steam.artFor(feed.key, "articles")
                url: steam.label(feed.key, "articles").cover || ""
            }

        }
    }
    Card {
        border.width: 0
        visible: steam.articles.length > 1 || !!steam.dataSet.articles?.next_cursor
        Layout.fillWidth: true
        pad: 10
        spacing: 4
        SteamTitle {
            text: "Последние публикации"
        }
        Repeater {
            model: steam.articles.filter(a => a.news_id !== feed.lead?.news_id)
            SteamRow {
                required property var modelData
                readonly property var article: modelData
                readonly property string gameKey: "steam:" + article.app_ids[0]
                Accessible.name: article.title
                onClicked: {
                    steam.newsKey = article.news_id;
                    steam.scrollTop();
                }
                SteamCover {
                    visible: !steam.compact
                    large: steam.artFor(gameKey, "articles")
                    url: steam.label(gameKey, "articles").cover || ""
                    implicitWidth: steam.wide ? 174 : 112
                    implicitHeight: steam.wide ? 82 : 54
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    SteamNote {
                        text: (article.read ? "" : "●   ") + steam.caption(gameKey, "articles") + "    ·    " + (S.news[article.type] || "Публикация") + "    ·    " + S.stamp(article.published_at.value)
                        color: article.read ? Theme.muted : Theme.blue
                    }
                    SteamTitle {
                        text: article.title
                        size: steam.compact ? 16 : 19
                    }
                    SteamNote {
                        text: article.excerpt || ""
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }
                }
                Glyph {
                    symbol: "caret-right"
                }
            }
        }
        SteamButton {
            visible: !!steam.dataSet.articles?.next_cursor
            enabled: !steam.pending.articles
            text: "Ещё публикации"
            onClicked: steam.articlesPage(true)
        }
    }
}
