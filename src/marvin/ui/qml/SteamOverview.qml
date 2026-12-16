import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: overview
    objectName: "steamOverview"
    spacing: steam.compact ? 16 : 24
    readonly property var discounts: (steam.dataSet.wishes?.data || []).filter(w => w.price.value?.discount_pct > 0).slice(0, 3)
    readonly property var offer: discounts[0]
    readonly property var issues: ["library", "activity", "wishlist", "news"].filter(k => steam.profile[k] && steam.status[k]?.some(s => s.state !== "fresh"))
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            SteamTitle { text: "Сегодня в вашей коллекции"; size: steam.compact ? 23 : 32 }
            SteamNote { text: "Желаемое, публикации и ваши игры" }
        }
        SteamButton { text: "Обновить"; variant: "link"; glyph: "arrows-clockwise"; onClicked: steam.refresh() }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.wide ? 2 : 1
        columnSpacing: 24
        rowSpacing: 20
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 6
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignTop
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                SteamTitle { text: "Скидки в желаемом"; size: 20 }
                SteamButton { text: "Все цены"; variant: "link"; onClicked: steam.go(2) }
            }
            SteamCover {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                hero: true
                url: overview.offer?.metadata.cover_url.value || ""
                large: steam.artFor(overview.offer?.metadata.game_key, "wishes")
                implicitHeight: offerText.implicitHeight + (steam.compact ? 28 : 40)
                ColumnLayout {
                    id: offerText
                    x: steam.compact ? 14 : 20
                    y: x
                    width: parent.width - x * 2
                    spacing: 10
                    SteamNote {
                        text: S.countries[S.regions.indexOf(steam.profile.country)] + " · " + S.currencies[S.regions.indexOf(steam.profile.country)]
                    }
                    SteamTitle {
                        text: overview.offer ? S.title(overview.offer.metadata) : "Предложения из вашего списка"
                        size: steam.compact ? 24 : 32
                    }
                    SteamPriceBlock {
                        visible: !!overview.offer
                        entry: overview.offer
                        projection: steam.dataSet.wishes?.panel?.prices?.[overview.offer?.metadata.game_key]
                    }
                    SteamNote {
                        visible: !overview.offer
                        text: !steam.profile.wishlist ? "Включите список желаемого в настройках Steam." : !steam.profile.store ? "Для цен включите витрину Steam." : !steam.dataSet.wishes?.data ? "Список ещё не получен. Сохранённые предложения появятся после разрешённой проверки." : !steam.coverage?.prices ? "Подтверждённых цен пока нет." : "В полученных ценах скидок нет. Остальные игры доступны в желаемом."
                    }
                    SteamButton {
                        text: overview.offer ? "История этой цены" : "Открыть желаемое"
                        variant: "link"
                        onClicked: {
                            steam.go(2);
                            if (overview.offer) steam.selectWish(overview.offer.metadata.game_key);
                        }
                    }
                }
            }
            Repeater {
                model: overview.discounts.slice(1)
                SteamRow {
                    required property var modelData
                    Accessible.name: S.title(modelData.metadata)
                    onClicked: { steam.go(2); steam.selectWish(modelData.metadata.game_key); }
                    SteamCover { url: modelData.metadata.cover_url.value || ""; implicitWidth: steam.compact ? 56 : 96; implicitHeight: steam.compact ? 28 : 45 }
                    ColumnLayout {
                        Layout.fillWidth: true
                        SteamTitle { text: S.title(modelData.metadata); size: 16 }
                        SteamNote { text: S.priceFreshness(modelData, steam.dataSet.wishes?.panel?.prices?.[modelData.metadata.game_key], true) }
                    }
                    ColumnLayout {
                        Txt { text: "−" + modelData.price.value.discount_pct + " %"; color: Theme.green; size: 13; Layout.alignment: Qt.AlignRight }
                        Txt { text: S.priceLabel(modelData); strong: true; Layout.alignment: Qt.AlignRight }
                    }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 5
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignTop
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                SteamTitle { text: "Новости ваших игр"; size: 20 }
                SteamButton { text: "Вся лента"; variant: "link"; onClicked: steam.go(4) }
            }
            Repeater {
                model: steam.articles.slice(0, 3)
                SteamRow {
                    required property var modelData
                    readonly property string key: "steam:" + modelData.app_ids[0]
                    Accessible.name: modelData.title
                    onClicked: { steam.newsKey = modelData.news_id; steam.go(4); }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 7
                        SteamNote { text: steam.caption(key, "articles") + " · " + (S.news[modelData.type] || "Публикация"); color: Theme.blue }
                        SteamTitle { text: modelData.title; size: steam.compact ? 18 : 22 }
                        SteamNote { text: modelData.excerpt || ""; maximumLineCount: 2; elide: Text.ElideRight }
                        SteamNote { text: (modelData.publisher || "Steam") + " · " + S.stamp(modelData.published_at.value) + (modelData.read ? "" : " · Не прочитано"); size: 13 }
                    }
                    Glyph { symbol: "caret-right"; implicitWidth: 16; implicitHeight: 16 }
                }
            }
            SteamNote { text: steam.articles.length ? "" : !steam.profile.news ? "Новости отключены. Источники можно выбрать в настройках." : S.status(steam.status.news) }
        }
    }
    SteamNote {
        text: overview.issues.map(k => ({library:"Библиотека",activity:"Сессии",wishlist:"Желаемое",news:"Новости"})[k] + " · " + S.source(steam.status[k])).join("\n")
        color: Theme.amber
    }
    RowLayout {
        Layout.fillWidth: true
        SteamTitle { text: steam.current ? "Сейчас в игре" : "Ваша коллекция"; size: 22 }
        SteamButton { text: "Библиотека"; variant: "link"; onClicked: steam.go(1) }
    }
    SteamRow {
        visible: !!steam.current
        Accessible.name: steam.current ? steam.caption(steam.current.game_key) : ""
        onClicked: steam.openGame(steam.current.game_key)
        Glyph { symbol: "play"; color: Theme.green }
        SteamTitle { text: steam.current ? steam.caption(steam.current.game_key) : ""; size: 19 }
        Txt { text: steam.activeTime; strong: true; color: Theme.green }
    }
    Repeater {
        model: (steam.dataSet.library?.data || []).slice(0, 3)
        SteamRow {
            required property var modelData
            Accessible.name: S.title(modelData.metadata)
            onClicked: steam.openGame(modelData.metadata.game_key)
            SteamCover { url: modelData.metadata.cover_url.value || ""; implicitWidth: steam.compact ? 64 : 112; implicitHeight: steam.compact ? 32 : 53 }
            ColumnLayout {
                Layout.fillWidth: true
                SteamTitle { text: S.title(modelData.metadata); size: 17 }
                SteamNote { text: modelData.last_played_at.value ? "Последний запуск · " + S.stamp(modelData.last_played_at.value) : "Нет подтверждённой даты запуска" }
            }
            Txt { text: S.lifetime(modelData.lifetime_minutes.value); color: Theme.muted }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        SteamTitle { text: "Игровая активность"; size: 22 }
        SteamButton { text: "Все сессии"; variant: "link"; onClicked: steam.go(3) }
    }
    SteamDays { overview: true }
    SteamButton { text: "Находки Dot"; variant: "link"; onClicked: steam.go(5) }
}
