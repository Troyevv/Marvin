import QtQuick
import QtQuick.Layouts

Card {
    id: card
    objectName: "windowsUpdateCard"
    property var update: panel.state.updates || ({})
    readonly property bool fetching: update.phase === "download"
    readonly property bool waiting: update.phase === "waiting"
    readonly property bool busy: fetching || waiting || ["prepare", "checking"].includes(update.phase)
    function mib(n) { return ((n || 0) / 1048576).toLocaleString(Qt.locale(), 'f', 1) + " МиБ" }
    SectionTitle {
        Layout.fillWidth: true
        title: "Обновления"
        glyph: "package"
    }
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            Txt { text: "Установлено"; color: Theme.muted; size: 12 }
            Txt { text: card.update.current || marvinVersion; strong: true }
        }
        Choice {
            Accessible.name: "Канал обновлений"
            enabled: !card.busy
            model: ["Stable", "Preview"]
            currentIndex: card.update.channel === "Preview" ? 1 : 0
            onActivated: index => panel.updateAction("channel", model[index])
        }
    }
    Txt {
        Layout.fillWidth: true
        visible: !!card.update.target
        text: "Новая версия  " + (card.update.target || "")
        strong: true
    }
    function showHistory(scope) {
        panel.updateAction("history", scope + "|||0|0")
        shell.go("releaseHistory", scope)
    }
    Repeater {
        model: (card.update.offerStory?.rows || []).slice(0, 2)
        delegate: RowLayout {
            required property var modelData
            Layout.fillWidth: true
            Glyph { symbol: modelData.urgent ? "warning" : "list-checks"; color: modelData.urgent ? Theme.amber : Theme.blue; Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
            Txt { Layout.fillWidth: true; text: modelData.title || modelData.message; size: 14 }
        }
    }
    Txt { visible: !!card.update.offerNotice; Layout.fillWidth: true; color: Theme.amber; size: 13; text: card.update.offerNotice || "" }
    Flow {
        Layout.fillWidth: true; spacing: 8
        MarvinButton { visible: !!card.update.target || !!card.update.offerStory?.rows?.length; objectName: "openOfferHistory"; text: "Все изменения"; glyph: "list-checks"; onClicked: card.showHistory("offer") }
        MarvinButton { objectName: "openInstalledHistory"; variant: "link"; text: "История версий"; glyph: "clock"; onClicked: card.showHistory("installed") }
    }
    Bar { Layout.fillWidth: true; visible: card.fetching; value: card.update.total ? 100 * card.update.received / card.update.total : 0 }
    Txt {
        Layout.fillWidth: true
        text: card.fetching ? card.mib(card.update.received) + " / " + card.mib(card.update.total)
                            : card.update.message || "Проверка выполняется автоматически"
        textFormat: Text.PlainText
        color: card.update.phase === "error" ? Theme.amber : Theme.muted
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        MarvinButton {
            visible: !!card.update.consent && !card.busy
            variant: "primary"
            objectName: "confirmMarvinUpdate"
            text: "Обновить"
            onClicked: panel.updateAction("install", card.update.consent)
        }
        MarvinButton {
            visible: !card.busy
            objectName: "checkMarvinUpdate"
            text: "Проверить"
            onClicked: panel.updateAction("check", "")
        }
        MarvinButton {
            visible: card.update.phase === "available"
            text: "Позже"
            onClicked: panel.updateAction("later", "")
        }
        MarvinButton {
            visible: card.fetching || card.waiting
            text: card.fetching ? "Отменить" : "Позже"
            onClicked: panel.updateAction("cancel", "")
        }
    }
    Txt {
        visible: !!card.update.checked
        text: "Последняя проверка · " + (card.update.checked || "")
        color: Theme.muted; size: 12
    }
}
