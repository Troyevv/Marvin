import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Steam.js" as S

ColumnLayout {
    id: wishlist
    objectName: "steamWishlist"
    spacing: 12
    readonly property var result: steam.dataSet.wishes
    property bool filters: false
    property bool rate: false
    property bool lookup: false
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Список желаемого"
            size: steam.compact ? 20 : 24
        }
        SteamButton {
            text: "Витрина"
            glyph: "caret-down"
            selected: wishlist.lookup
            onClicked: wishlist.lookup = !wishlist.lookup
        }
    }
    SteamNote {
        text: S.countries[S.regions.indexOf(steam.profile.country)] + " · " + S.currencies[S.regions.indexOf(steam.profile.country)] + (wishlist.result?.panel?.total != null ? " · Игр в выборке " + wishlist.result.panel.total : "") + " · " + S.status(steam.status.wishlist)
    }
    Card {
        visible: wishlist.lookup
        Layout.fillWidth: true
        pad: 12
        SteamTitle {
            text: "Проверка витрины"
        }
        SteamNote {
            text: steam.profile.store ? "Введите номер игры из адреса страницы Steam. Проверяется выбранная витрина." : "Включите витрину в настройках Steam."
        }
        RowLayout {
            visible: !!steam.profile.store
            Layout.fillWidth: true
            Entry {
                id: idField
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                placeholderText: "AppID"
                maximumLength: 10
            }
            SteamButton {
                text: "К игре"
                enabled: /^[1-9]\d*$/.test(idField.text) && Number(idField.text) <= 4294967295
                onClicked: steam.openGame("steam:" + idField.text)
            }
        }
        SteamButton {
            variant: "link"
            text: "Изменить регион"
            onClicked: {
                steam.detail = "setup";
                steam.scrollTop();
            }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Entry {
            objectName: "steamWishSearch"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: steam.wishSearch
            placeholderText: "Поиск в желаемом"
            maximumLength: 120
            onTextEdited: {
                steam.wishSearch = text;
                delay.restart();
            }
        }
        SteamButton {
            visible: !steam.compact
            text: "Только со скидкой"
            selected: steam.sales
            onClicked: {
                steam.sales = !steam.sales;
                steam.wishes();
            }
        }
        SteamButton {
            text: "Фильтры"
            selected: wishlist.filters
            onClicked: wishlist.filters = !wishlist.filters
        }
    }
    Timer {
        id: delay
        interval: 280
        onTriggered: steam.wishes()
    }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        visible: wishlist.filters
        SteamButton {
            visible: steam.compact
            text: "Только со скидкой"
            selected: steam.sales
            onClicked: {
                steam.sales = !steam.sales;
                steam.wishes();
            }
        }
        Choice {
            model: ["Сначала скидки", "По цене", "По добавлению", "По релизу"]
            currentIndex: steam.wishSort
            onActivated: i => {
                steam.wishSort = i;
                steam.wishes();
            }
        }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        SteamButton {
            visible: !!steam.profile.wishlist
            objectName: "steamWishSync"
            text: "Обновить список"
            glyph: "arrows-clockwise"
            enabled: !steam.busy
            onClicked: steam.sync("wishlist")
        }
        SteamButton {
            visible: !!steam.wish && !!steam.profile.store
            objectName: "steamStoreSync"
            text: "Обновить цену"
            enabled: !steam.busy
            onClicked: steam.sync("store", steam.wish.metadata.app_id)
        }
        SteamButton {
            visible: !!steam.wish
            text: "Карточка игры"
            variant: "link"
            onClicked: steam.openGame(steam.wishKey)
        }
        SteamButton {
            text: "Курс и оценка"
            variant: "link"
            glyph: "caret-down"
            onClicked: wishlist.rate = !wishlist.rate
        }
    }
    SteamNote {
        text: steam.profile.country === "KZ" && steam.fx.state === "available" && Date.parse(steam.fx.quote.valid_until) > steam.clock ? "≈ ₽ · Оценка в RUB для бюджета. Может отличаться от суммы списания." : ""
    }
    SteamFx {
        visible: wishlist.rate
    }
    SteamState {
        section: "wishes"
        flag: "wishlist"
        emptyText: steam.sales || steam.wishSearch ? "Нет совпадений среди полученных данных" : "Список желаемого пуст"
    }
    Card {
        visible: !!wishlist.result?.data?.length
        Layout.fillWidth: true
        pad: 5
        spacing: 0
        ListView {
            id: offers
            objectName: "steamOffers"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredHeight: Math.min(steam.compact ? 250 : 284, Math.max(95, contentHeight))
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: wishlist.result?.data || []
            ScrollBar.vertical: MarvinScrollBar {}
            delegate: SteamRow {
                id: row
                required property var modelData
                readonly property var offer: modelData.price.value
                readonly property string sale: offer?.discount_pct ? "−" + offer.discount_pct + " %" : offer?.discount_pct === 0 ? "Без скидки" : ""
                readonly property string release: ({
                        coming_soon: "Ожидается",
                        early_access: "Ранний доступ",
                        released: "Вышла"
                    })[modelData.release_state.value] || ""
                width: offers.width
                chosen: modelData.metadata.game_key === steam.wishKey
                Accessible.name: S.title(modelData.metadata)
                onClicked: steam.selectWish(modelData.metadata.game_key)
                SteamCover {
                    url: row.modelData.metadata.cover_url.value || ""
                    implicitWidth: steam.compact ? 44 : 76
                    implicitHeight: steam.compact ? 28 : 40
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    SteamTitle {
                        text: S.title(row.modelData.metadata)
                        size: 15
                    }
                    SteamNote {
                        text: [row.release, row.modelData.release_label.value, steam.compact ? row.sale : ""].filter(Boolean).join(" · ")
                    }
                }
                Badge {
                    visible: !steam.compact && !!row.sale
                    ink: row.offer?.discount_pct ? Theme.green : Theme.muted
                    text: row.sale
                }
                ColumnLayout {
                    spacing: 3
                    Txt {
                        Layout.alignment: Qt.AlignRight
                        objectName: "steamEstimate"
                        text: S.estimate(row.modelData, steam.fx, steam.clock)
                        visible: !!text
                        color: Theme.blue
                        strong: true
                        size: 16
                    }
                    GridLayout {
                        Layout.alignment: Qt.AlignRight
                        columns: steam.compact ? 1 : 2
                        Txt {
                            Layout.alignment: Qt.AlignRight
                            text: S.priceLabel(row.modelData)
                            strong: true
                            size: 14
                        }
                        Txt {
                            Layout.alignment: Qt.AlignRight
                            visible: !!row.offer?.discount_pct && !!row.offer?.reference
                            text: S.money(row.offer?.reference)
                            color: Theme.muted
                            font.strikeout: true
                            size: 12
                        }
                    }
                }
                SteamButton {
                    glyph: "arrow-square-out"
                    text: steam.compact ? "" : "В Steam"
                    hint: "Открыть в Steam"
                    onClicked: steam.open(row.modelData.metadata.store_url)
                }
            }
        }
        SteamButton {
            visible: !!wishlist.result?.next_cursor
            text: "Ещё игры"
            variant: "link"
            enabled: !steam.pending.wishes
            onClicked: steam.wishes(true)
        }
    }
    SteamNote {
        text: steam.wish && !steam.wish.price.value ? "Выберите игру и обновите цену. Для неизвестного названия доступен номер игры в Steam." : ""
    }
    SteamHistory {
        visible: !!steam.wish && !!steam.profile.store
    }
}
