import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: feed
    objectName: "steamNews"
    spacing: 12
    readonly property var lead: steam.selectedNews
    readonly property string key: lead ? "steam:" + lead.app_ids[0] : ""
    property bool filters: false
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Новости Steam"
            size: 23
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
        visible: !!feed.lead
        Layout.fillWidth: true
        pad: 6
        GridLayout {
            columns: steam.compact ? 1 : 2
            Layout.fillWidth: true
            columnSpacing: 16
            rowSpacing: 8
            SteamCover {
                hero: true
                shade: false
                Layout.fillHeight: true
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 400
                implicitHeight: steam.compact ? 128 : 210
                url: steam.label(feed.key, "articles").cover || ""
                Rectangle {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: gameLabel.implicitHeight + 16
                    color: Qt.alpha(Theme.bg, .86)
                    Txt {
                        id: gameLabel
                        x: 12
                        width: parent.width - 24
                        anchors.verticalCenter: parent.verticalCenter
                        text: feed.key ? steam.caption(feed.key, "articles") : ""
                        strong: true
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 500
                Layout.minimumWidth: 0
                Layout.margins: 10
                spacing: 10
                SteamNote {
                    text: (S.news[feed.lead?.type] || "") + (feed.lead?.read ? "" : "   ·   ●  Не прочитано")
                    color: Theme.blue
                }
                SteamTitle {
                    text: feed.lead?.title || ""
                    size: 22
                }
                SteamNote {
                    text: feed.lead?.excerpt || ""
                    size: 15
                }
                SteamNote {
                    text: (feed.lead?.publisher || "Steam") + " · " + S.stamp(feed.lead?.published_at.value)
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
        }
    }
    Card {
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
                chosen: article.news_id === feed.lead?.news_id
                Accessible.name: article.title
                onClicked: {
                    steam.newsKey = article.news_id;
                    steam.scrollTop();
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    SteamNote {
                        text: article.read ? "Прочитано" : "●  Не прочитано"
                        color: article.read ? Theme.muted : Theme.blue
                    }
                    SteamTitle {
                        text: article.title
                        size: 16
                    }
                    SteamNote {
                        text: article.excerpt || ""
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }
                    SteamNote {
                        text: steam.caption("steam:" + article.app_ids[0], "articles") + " · " + S.news[article.type] + " · " + S.stamp(article.published_at.value)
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
