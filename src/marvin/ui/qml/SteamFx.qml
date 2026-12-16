import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

Card {
    id: fxCard
    border.width: 0
    objectName: "steamFx"
    Layout.fillWidth: true
    property bool edit: false
    property int mode: Math.max(0, ["auto", "manual", "off"].indexOf(steam.profile.fx?.mode || "off"))
    readonly property var quote: steam.fx.quote
    readonly property bool other: steam.profile.country !== "KZ"
    readonly property bool manual: mode === 1
    readonly property string value: field.text.trim().replace(",", ".")
    readonly property bool valid: /^-?\d+(\.\d+)?$/.test(value) && (manual ? Number(value) > 0 && Number(value) < 1000000 : Math.abs(Number(value)) <= 50)
    pad: 15
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Оценка в RUB"
        }
        SteamButton {
            text: fxCard.edit ? "Отмена" : "Изменить"
            visible: !fxCard.other
            variant: "link"
            onClicked: fxCard.edit = !fxCard.edit
        }
    }
    SteamTitle {
        size: 21
        color: Theme.blue
        visible: !fxCard.other && steam.fx.state === "available" && !!fxCard.quote && Date.parse(fxCard.quote.valid_until) > steam.clock
        text: visible ? "1 KZT ≈ " + Number(fxCard.quote.effective_rate).toLocaleString(Qt.locale("ru_RU"), "f", 6) + " RUB" : ""
    }
    SteamNote {
        text: fxCard.other ? "Оценка доступна для витрины Казахстана." : steam.fx.state === "disabled" ? "Выключена · только KZT" : fxCard.quote && Date.parse(fxCard.quote.valid_until) > steam.clock ? (fxCard.quote.source === "nbk" ? "НБК · " + fxCard.quote.effective_date + " · проверено " + S.stamp(fxCard.quote.checked_at) : "Вручную") + (Number(fxCard.quote.adjustment_pct) ? " · поправка " + fxCard.quote.adjustment_pct + " %" : "") + " · до " + S.stamp(fxCard.quote.valid_until) : fxCard.quote || steam.fx.reason === "expired" ? "Срок курса истёк. Показываем только KZT." : "Актуальный курс пока не получен."
    }
    SteamNote {
        text: "Оценка может отличаться от суммы списания. История, скидки и уведомления остаются в исходной валюте."
    }
    ColumnLayout {
        visible: fxCard.edit && !fxCard.other
        Layout.fillWidth: true
        Choice {
            objectName: "steamFxMode"
            Layout.fillWidth: true
            model: ["Автоматически · НБК", "Ручной курс", "Только KZT"]
            currentIndex: fxCard.mode
            onActivated: i => fxCard.mode = i
        }
        SteamNote {
            text: fxCard.mode === 2 ? "" : fxCard.manual ? "RUB за 1 KZT" : "Поправка к курсу НБК · от −50 до +50 %"
        }
        Entry {
            id: field
            Layout.fillWidth: true
            visible: fxCard.mode !== 2
            maximumLength: 18
            text: fxCard.manual ? (steam.profile.fx?.manual || "") : (steam.profile.fx?.adjustment || "0")
            placeholderText: "Введите курс"
        }
        Choice {
            id: ttl
            visible: fxCard.manual
            Layout.fillWidth: true
            model: ["На 1 день", "На 7 дней", "На 30 дней"]
        }
        SteamOption {
            id: share
            visible: fxCard.manual
            title: "Делиться ручной оценкой с MCP"
            checked: !!steam.profile.fx?.share_manual
        }
        SteamNote {
            text: fxCard.mode !== 2 && !fxCard.valid ? "Проверьте значение курса или поправки." : ""
            color: Theme.amber
        }
        SteamButton {
            objectName: "steamSaveRate"
            text: "Сохранить"
            variant: "primary"
            enabled: !steam.busy && (fxCard.mode === 2 || fxCard.valid)
            onClicked: steam.save("fx", fxCard.mode === 2 ? {
                mode: "off"
            } : fxCard.manual ? {
                mode: "manual",
                manual: fxCard.value,
                share_manual: share.checked,
                until: new Date(Date.now() + 86400000 * [1, 7, 30][ttl.currentIndex]).toISOString()
            } : {
                mode: "auto",
                adjustment: fxCard.value
            })
        }
    }
    SteamButton {
        visible: !fxCard.edit && !fxCard.other && steam.profile.fx?.mode === "auto"
        text: "Проверить курс НБК"
        enabled: !steam.busy
        onClicked: steam.sync("fx")
    }
}
