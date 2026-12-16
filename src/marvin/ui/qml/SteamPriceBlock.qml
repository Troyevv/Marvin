import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

// One observed regional quote. A saved quote is never labelled as a live offer.
ColumnLayout {
    id: priceBlock
    property var entry
    property var projection
    property var fx: steam.fx
    property string freshnessName: ""
    property string estimateName: ""
    property bool actions: true
    readonly property var quote: entry?.price?.value
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    spacing: 8
    Flow {
        visible: !!steam.profile.store
        Layout.fillWidth: true
        spacing: 12
        Badge {
            visible: !!priceBlock.quote?.discount_pct
            text: "−" + (priceBlock.quote?.discount_pct || 0) + " %"
            ink: Theme.green
        }
        Txt {
            visible: !!priceBlock.quote?.discount_pct && !!priceBlock.quote?.reference
            text: S.money(priceBlock.quote?.reference)
            font.strikeout: true
            color: Theme.muted
            size: 15
        }
        Txt {
            text: S.priceLabel(priceBlock.entry)
            size: steam.compact ? 25 : 32
            strong: true
        }
    }
    SteamNote {
        visible: !!steam.profile.store && !!text
        objectName: priceBlock.estimateName
        text: S.estimate(priceBlock.entry, priceBlock.fx, steam.clock)
        size: 15
    }
    SteamNote {
        visible: !!steam.profile.store && !!text
        objectName: priceBlock.freshnessName
        text: S.priceFreshness(priceBlock.entry, priceBlock.projection, false)
    }
    Flow {
        visible: priceBlock.actions
        Layout.fillWidth: true
        spacing: 8
        SteamButton {
            objectName: "steamOpenClient"
            text: "В Steam"
            glyph: "arrow-square-out"
            variant: "primary"
            enabled: !!priceBlock.entry?.metadata
            onClicked: steam.openSteam(priceBlock.entry.metadata.app_id)
        }
        SteamButton {
            visible: !!steam.profile.store
            objectName: "steamStoreSync"
            text: steam.primaryBusy ? "Проверяем цену…" : "Обновить цену"
            enabled: !!priceBlock.entry?.metadata && !steam.primaryBusy && !steam.pending.save
            onClicked: steam.sync("store", priceBlock.entry.metadata.app_id)
        }
    }
}
