import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Steam.js" as S

ColumnLayout {
    id: wishlist
    readonly property alias list: offers
    objectName: "steamWishlist"
    function visibleApps() {
        const first = Math.max(0, Math.floor((offers.contentY - offers.originY) / offers.rowHeight));
        const count = Math.ceil(offers.height / offers.rowHeight) + 1;
        return (offers.model || []).slice(first, first + Math.min(count, 24)).map(g => g.metadata.app_id);
    }
    spacing: 12
    readonly property var result: steam.dataSet.wishes
    property bool filters: false
    property bool rate: false
    property bool lookup: false
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Список желаемого"
            size: steam.compact ? 21 : 28
        }
        SteamButton {
            text: "Витрина"
            glyph: "caret-down"
            selected: wishlist.lookup
            onClicked: wishlist.lookup = !wishlist.lookup
        }
    }
    SteamNote {
        text: S.countries[S.regions.indexOf(steam.profile.country)] + " · " + S.currencies[S.regions.indexOf(steam.profile.country)] + (wishlist.result?.panel?.total != null ? " · Игр в выборке " + wishlist.result.panel.total : "") + (steam.status.wishlist?.[0]?.state === "fresh" ? " · " + S.status(steam.status.wishlist) : "")
    }
    Card {
        border.width: 0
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
    GridLayout {
        Layout.fillWidth: true
        columns: steam.width >= 1280 ? 2 : 1
        Flow {
            Layout.fillWidth: true
            Layout.preferredWidth: 700
            spacing: 8
            SteamButton {
                visible: !!steam.profile.wishlist
                objectName: "steamWishSync"
                text: "Только список"
                glyph: "arrows-clockwise"
                enabled: !steam.primaryBusy && !steam.pending.save
                onClicked: steam.sync("wishlist")
            }
            SteamButton {
                visible: !!steam.wish && !!steam.profile.store
                objectName: "steamStoreSync"
                text: "Обновить цену"
                variant: "primary"
                enabled: !steam.primaryBusy && !steam.pending.save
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
            horizontalAlignment: steam.width >= 1280 ? Text.AlignRight : Text.AlignLeft
            objectName: "steamRateNote"
            text: (!wishlist.rate && steam.rateIssue) || (!!steam.wish && steam.profile.country === "KZ" && steam.fx.state === "available" && Date.parse(steam.fx.quote.valid_until) > steam.clock ? "≈ ₽ — оценка для бюджета. Сумма списания может отличаться." : "")
        }
    }
    SteamNote {
        objectName: "steamWishPriceFreshness"
        visible: !!steam.wish && !!steam.profile.store
        text: S.priceFreshness(steam.wish, wishlist.result?.panel?.prices?.[steam.wishKey], false)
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
        border.width: 0
        visible: !!wishlist.result?.data?.length
        Layout.fillWidth: true
        pad: 5
        spacing: 0
        ListView {
            id: offers
            objectName: "steamOffers"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            readonly property int rowHeight: steam.compact ? 96 : 80
            Layout.preferredHeight: rowHeight * Math.min(count, steam.compact ? 2 : 4)
            snapMode: ListView.SnapToItem
            function revealSelection() {
                const i = model.findIndex(g => g.metadata.game_key === steam.wishKey);
                if (i >= 0)
                    positionViewAtIndex(i, ListView.Contain);
            }
            onModelChanged: if (!steam.loadingGames) Qt.callLater(revealSelection)
            onHeightChanged: Qt.callLater(revealSelection)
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
                height: offers.rowHeight
                chosen: modelData.metadata.game_key === steam.wishKey
                Accessible.name: S.title(modelData.metadata)
                onClicked: steam.selectWish(modelData.metadata.game_key)
                SteamCover {
                    large: steam.artFor(row.modelData.metadata.game_key, "wishes")
                    url: row.modelData.metadata.cover_url.value || ""
                    implicitWidth: steam.compact ? 54 : 132
                    implicitHeight: steam.compact ? 27 : 62
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    SteamTitle {
                        text: S.title(row.modelData.metadata)
                        size: steam.compact ? 14 : 17
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        ToolTip.visible: truncated && row.hovered
                        ToolTip.text: text
                    }
                    SteamNote {
                        text: [row.release, row.modelData.release_label.value, steam.compact ? row.sale : ""].filter(Boolean).join(" · ")
                        maximumLineCount: steam.compact ? 2 : 1
                        elide: Text.ElideRight
                    }
                }
                Badge {
                    visible: !steam.compact && !!row.sale
                    ink: row.offer?.discount_pct ? Theme.green : Theme.muted
                    text: row.sale
                    implicitHeight: row.offer?.discount_pct ? 32 : 26
                }
                ColumnLayout {
                    spacing: 3
                    Layout.preferredWidth: steam.compact ? 84 : 145
                    GridLayout {
                        Layout.alignment: Qt.AlignRight
                        columns: steam.compact ? 1 : 2
                        columnSpacing: 9
                        Txt {
                            Layout.alignment: Qt.AlignRight
                            visible: !!row.offer?.discount_pct && !!row.offer?.reference
                            text: S.money(row.offer?.reference)
                            color: Theme.muted
                            font.strikeout: true
                            size: 13
                        }
                        Txt {
                            Layout.alignment: Qt.AlignRight
                            text: S.priceLabel(row.modelData)
                            strong: true
                            size: steam.compact ? 15 : 20
                            color: row.offer?.discount_pct ? Theme.green : Theme.text
                        }
                    }
                    Txt {
                        Layout.alignment: Qt.AlignRight
                        Layout.maximumWidth: steam.compact ? 110 : 180
                        text: S.priceFreshness(row.modelData, wishlist.result?.panel?.prices?.[row.modelData.metadata.game_key], true)
                        color: Theme.muted
                        size: 11
                        elide: Text.ElideRight
                    }
                    Txt {
                        Layout.alignment: Qt.AlignRight
                        objectName: "steamEstimate"
                        text: S.estimate(row.modelData, steam.fx, steam.clock)
                        visible: !!text
                        color: Theme.muted
                        size: 14
                    }
                }
                SteamButton {
                    glyph: "arrow-square-out"
                    text: steam.wide ? "В Steam" : ""
                    variant: "ghost"
                    hint: "Открыть в Steam"
                    onClicked: steam.openSteam(row.modelData.metadata.app_id)
                }
            }
        }
        SteamButton {
            visible: !!wishlist.result?.next_cursor || !!wishlist.result?.panel?.has_more
            text: "Ещё игры"
            variant: "link"
            enabled: !steam.pending.wishes
            onClicked: steam.wishes(true)
        }
    }
    SteamNote {
        text: steam.wish && !steam.wish.price.value
            && !["free", "coming_soon", "unavailable"].includes(steam.wish.metadata.availability?.value) ? "Цена не подтверждена. Номер игры показан, если Steam ещё не передал название." : ""
    }
    SteamHistory {
        visible: !!steam.wish && !!steam.profile.store
    }
}
