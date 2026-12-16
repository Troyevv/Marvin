import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Steam.js" as S

ColumnLayout {
    id: wishlist
    readonly property alias list: offers
    objectName: "steamWishlist"
    readonly property var result: steam.dataSet.wishes
    property bool filters: false
    property bool rate: false
    property bool lookup: false
    spacing: 16
    function visibleApps() {
        const first = Math.max(0, Math.floor((offers.contentY - offers.originY) / offers.rowHeight));
        return (offers.model || []).slice(first, first + Math.min(24, Math.ceil(offers.height / offers.rowHeight) + 1)).map(g => g.metadata.app_id);
    }
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            SteamTitle { text: "Желаемое и цены"; size: steam.compact ? 23 : 32 }
            SteamNote { text: S.countries[S.regions.indexOf(steam.profile.country)] + " · " + S.currencies[S.regions.indexOf(steam.profile.country)] + (wishlist.result?.panel?.total != null ? " · Игр в выборке " + wishlist.result.panel.total : "") }
        }
        SteamButton {
            visible: !!steam.profile.wishlist
            objectName: "steamWishSync"
            text: "Только список"
            glyph: "arrows-clockwise"
            enabled: !steam.primaryBusy && !steam.pending.save
            onClicked: steam.sync("wishlist")
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Entry {
            objectName: "steamWishSearch"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: steam.wishSearch
            placeholderText: "Найти игру в желаемом"
            maximumLength: 120
            onTextEdited: { steam.wishSearch = text; delay.restart(); }
        }
        SteamButton {
            visible: !steam.compact
            text: "Со скидкой"
            selected: steam.sales
            onClicked: { steam.sales = !steam.sales; steam.wishes(); }
        }
        SteamButton { text: "Фильтры"; selected: wishlist.filters; onClicked: wishlist.filters = !wishlist.filters }
    }
    Timer { id: delay; interval: 280; onTriggered: steam.wishes() }
    Flow {
        visible: wishlist.filters
        Layout.fillWidth: true
        spacing: 8
        SteamButton {
            visible: steam.compact
            text: "Со скидкой"
            selected: steam.sales
            onClicked: { steam.sales = !steam.sales; steam.wishes(); }
        }
        Choice {
            model: ["Сначала скидки", "По цене", "По добавлению", "По релизу"]
            currentIndex: steam.wishSort
            onActivated: i => { steam.wishSort = i; steam.wishes(); }
        }
        SteamButton { text: "Витрина по AppID"; selected: wishlist.lookup; onClicked: wishlist.lookup = !wishlist.lookup }
        SteamButton { text: "Курс и оценка"; selected: wishlist.rate; onClicked: wishlist.rate = !wishlist.rate }
    }
    Card {
        visible: wishlist.lookup && wishlist.filters
        Layout.fillWidth: true
        border.width: 0
        pad: 14
        SteamTitle { text: "Другая игра в Steam" }
        SteamNote { text: steam.profile.store ? "Введите AppID из адреса страницы Steam. Используется выбранный регион." : "Включите витрину в настройках Steam." }
        RowLayout {
            visible: !!steam.profile.store
            Layout.fillWidth: true
            Entry { id: idField; Layout.fillWidth: true; Layout.minimumWidth: 0; placeholderText: "AppID"; maximumLength: 10 }
            SteamButton { text: "К игре"; enabled: /^[1-9]\d*$/.test(idField.text) && Number(idField.text) <= 4294967295; onClicked: steam.openGame("steam:" + idField.text) }
        }
        SteamButton { text: "Изменить регион"; variant: "link"; onClicked: { steam.detail = "setup"; steam.scrollTop(); } }
    }
    SteamFx { visible: wishlist.rate && wishlist.filters }
    SteamState { section: "wishes"; flag: "wishlist"; emptyText: steam.sales || steam.wishSearch ? "Нет совпадений среди полученных данных" : "Список желаемого пуст" }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.wide ? 2 : 1
        columnSpacing: 22
        rowSpacing: 16
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: 5
            Layout.alignment: Qt.AlignTop
            spacing: 8
            ListView {
                id: offers
                objectName: "steamOffers"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                readonly property int rowHeight: steam.compact ? 112 : 126
                spacing: 6
                Layout.preferredHeight: rowHeight * Math.min(count, steam.compact ? 2 : 4)
                snapMode: ListView.SnapToItem
                function revealSelection() {
                    const i = model.findIndex(g => g.metadata.game_key === steam.wishKey);
                    if (i >= 0) positionViewAtIndex(i, ListView.Contain);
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
                    width: offers.width
                    height: offers.rowHeight - 6
                    chosen: modelData.metadata.game_key === steam.wishKey
                    Accessible.name: S.title(modelData.metadata)
                    onClicked: steam.selectWish(modelData.metadata.game_key)
                    SteamCover {
                        large: steam.artFor(row.modelData.metadata.game_key, "wishes")
                        url: row.modelData.metadata.cover_url.value || ""
                        implicitWidth: steam.compact ? 56 : 110
                        implicitHeight: steam.compact ? 40 : 76
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 5
                        SteamTitle {
                            text: S.title(row.modelData.metadata)
                            size: steam.compact ? 15 : 18
                            maximumLineCount: 2
                            elide: Text.ElideRight
                            ToolTip.visible: truncated && (row.hovered || row.visualFocus)
                            ToolTip.text: text
                        }
                        SteamNote {
                            text: row.offer?.discount_pct ? "−" + row.offer.discount_pct + " % · " + S.priceLabel(row.modelData) : S.priceLabel(row.modelData)
                            color: row.offer?.discount_pct ? Theme.green : Theme.text
                            size: 16
                            strong: true
                        }
                        SteamNote {
                            objectName: "steamEstimate"
                            text: S.estimate(row.modelData, steam.fx, steam.clock)
                            size: 13
                        }
                        SteamNote {
                            text: S.priceFreshness(row.modelData, wishlist.result?.panel?.prices?.[row.modelData.metadata.game_key], true)
                            size: 12
                            maximumLineCount: 1
                            elide: Text.ElideRight
                        }
                    }
                    SteamButton {
                        glyph: "arrow-square-out"
                        hint: "Открыть в Steam"
                        variant: "ghost"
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
        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: 6
            Layout.alignment: Qt.AlignTop
            spacing: 14
            visible: !!steam.wish
            Card {
                Layout.fillWidth: true
                border.width: 0
                pad: steam.compact ? 14 : 20
                spacing: 12
                SteamNote { text: "ВЫБРАННАЯ ИГРА"; size: 12; font.letterSpacing: 1.2 }
                SteamTitle { text: S.title(steam.wish?.metadata); size: steam.compact ? 23 : 28 }
                SteamPriceBlock {
                    visible: !!steam.profile.store
                    entry: steam.wish
                    projection: wishlist.result?.panel?.prices?.[steam.wishKey]
                    freshnessName: "steamWishPriceFreshness"
                }
                SteamNote { text: steam.wish?.release_label.value || "" }
                SteamButton { text: "Карточка игры"; variant: "link"; onClicked: steam.openGame(steam.wishKey) }
                SteamNote {
                    objectName: "steamRateNote"
                    text: (!wishlist.rate && steam.rateIssue) || (steam.profile.country === "KZ" && steam.fx.state === "available" && Date.parse(steam.fx.quote.valid_until) > steam.clock ? "≈ ₽ — оценка для бюджета. Сумма списания может отличаться." : "")
                }
            }
            SteamHistory { visible: !!steam.wish && !!steam.profile.store }
        }
    }
}
