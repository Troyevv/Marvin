import QtQuick
import QtQuick.Layouts

Card {
    id: card
    objectName: "windowsUpdateCard"
    property var update: panel.state.updates || ({})
    readonly property bool fetching: update.phase === "download"
    readonly property bool prepared: update.phase === "ready"
    readonly property bool busy: fetching || ["preflight", "verify", "prepare", "install", "checking"].includes(update.phase)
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
    MarvinButton {
        objectName: "openUpdateResult"
        visible: !!card.update.result
        text: "Результат установки"
        onClicked: shell.showUpdateResult()
    }
    UpdateDiagnostic { visible: !!card.update.diagnostic; report: card.update.diagnostic || "" }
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
    readonly property var stages: [
        {label:"Проверка",icon:"magnifying-glass"}, {label:"Загрузка",icon:"download-simple"},
        {label:"Подпись и файл",icon:"shield-check"}, {label:"Подготовка",icon:"package"},
        {label:"Перезапуск",icon:"power"}, {label:"Установка",icon:"hard-drives"}]
    readonly property int stage: ({checking:0, available:0, deferred:0, preflight:0, download:1, verify:2, prepare:3, ready:4, install:5})[update.phase] ?? -1
    GridLayout {
        Layout.fillWidth: true; visible: card.stage >= 0
        columns: width < 380 ? 2 : width < 700 ? 3 : 6
        uniformCellWidths: true; rowSpacing: 7; columnSpacing: 8
        Repeater {
            model: card.stages
            ColumnLayout {
                required property int index
                required property var modelData
                readonly property color ink: index === card.stage ? Theme.blue : index < card.stage ? Theme.green : Theme.muted
                Layout.fillWidth: true; spacing: 5
                Rectangle { Layout.fillWidth: true; implicitHeight: 3; color: index <= card.stage ? parent.ink : Theme.border; radius: 1 }
                StatusLabel { Layout.fillWidth: true; label: modelData.label; glyph: modelData.icon; ink: parent.ink }
            }
        }
    }
    RowLayout {
        visible: card.fetching; Layout.fillWidth: true
        Txt { Layout.fillWidth: true; color: Theme.muted; text: card.mib(card.update.received) +
            (card.update.total > 0 ? " из " + card.mib(card.update.total) : " загружено") }
        Txt { visible: card.update.total > 0; strong: true; size: 22
            text: Math.floor(100*(card.update.received || 0)/Math.max(1,card.update.total || 0))+"%" }
    }
    Bar { Layout.fillWidth: true; visible: card.fetching && card.update.total > 0
        value: card.update.total > 0 ? 100*card.update.received/card.update.total : 0 }
    StatusLabel { Layout.fillWidth: true; label: card.update.message || "Автоматическая проверка включена"
        glyph: card.prepared ? "check-circle" : card.update.phase === "error" ? "warning" : "info"
        ink: card.prepared ? Theme.green : card.update.phase === "error" ? Theme.amber : Theme.muted }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        MarvinButton {
            visible: !!card.update.consent && !card.busy && !card.prepared
            variant: "primary"
            objectName: "confirmMarvinUpdate"
            text: "Скачать и подготовить"
            onClicked: panel.updateAction("install", card.update.consent)
        }
        MarvinButton { visible: card.prepared; objectName: "restartPreparedUpdate"; variant: "primary"
            text: "Перезапустить"; glyph: "arrows-clockwise"; onClicked: panel.updateAction("restart", card.update.consent) }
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
            visible: card.fetching || card.prepared
            text: card.fetching ? "Отменить загрузку" : "Отменить подготовленное"
            onClicked: panel.updateAction("cancel", "")
        }
    }
    Txt {
        visible: !!card.update.checked
        text: "Последняя проверка · " + (card.update.checked || "")
        color: Theme.muted; size: 12
    }
}
