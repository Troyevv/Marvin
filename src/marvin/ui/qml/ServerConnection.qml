import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: root
    spacing: 16
    property var catalogue: ({})
    property string ticket: ""
    property string problem: ""
    property bool deferred: false
    property bool pairing: false
    property bool browsing: false
    readonly property bool directReady: !!panel.state.settings?.tunnel_id && !!panel.state.settings?.connect_at_start
    readonly property bool viaServer: !!catalogue.connected_mode
    readonly property bool showServer: viaServer || browsing
    readonly property bool working: busy || !!catalogue.action || !!catalogue.joining
    property string query: ""
    property string device: ""
    property int page: 0
    readonly property bool paired: !!catalogue.state && catalogue.state !== "unpaired"
    readonly property bool busy: ticket !== ""
    readonly property bool compact: width < 850


    function request(operation, fields) {
        if (busy) return
        problem = ""
        ticket = Date.now().toString() + "-" + Math.random().toString()
        panel.serverRequest(ticket, operation, fields || {})
    }
    function read(refresh) {
        request(refresh ? "server_refresh" : "server_catalogue", {query: query, page: page, device: device})
    }
    function wizard(open) {
        pairing = open
        device = ""
        browsing = paired
        query = ""
        page = 0
        problem = ""
        if (!open) read(false)
    }
    Component.onCompleted: read(true)
    Connections {
        target: panel
        function onChanged() {
            if ((root.pairing && !root.busy && !root.catalogue.joining) || panel.state.server_generation === undefined ||
                panel.state.server_generation === root.catalogue.generation) return
            if (root.busy) root.deferred = true
            else root.read(false)
        }
        function onServerResult(ticket, operation, result) {
            if (ticket !== root.ticket) return
            root.ticket = ""
            const again = root.deferred
            root.deferred = false
            if (result.error) {
                root.problem = result.error
                return
            }
            if (operation === "server_pair_begin" || operation === "server_pair_inspect") {
                wizardPage.item.advance(operation, result)
                return
            }
            if (operation !== "server_catalogue" && operation !== "server_refresh") root.device = ""
            if (operation === "server_mode" || operation === "server_forget" || result.connected_mode)
                root.browsing = false
            const quick = root.pairing && (root.catalogue.joining || operation === "server_pair_quick")
            root.catalogue = result
            root.page = result.page
            if (again && result.generation !== panel.state.server_generation && (!root.pairing || quick))
                Qt.callLater(root.read, false)
            if (operation === "server_pair_confirm" || operation === "server_forget" || (quick && root.paired && !result.joining)) {
                root.pairing = false
                root.browsing = (quick || operation === "server_pair_confirm") && !root.viaServer
                root.query = ""
            }
        }
    }
    Card {
        Layout.fillWidth: true
        objectName: "server-mode-card"
        visible: !root.pairing
        pad: root.compact ? 12 : 16
        spacing: 10
        GridLayout {
            columns: root.compact ? 1 : 2
            columnSpacing: 18
            rowSpacing: 12
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                glyph: root.viaServer || !root.catalogue.link ? "stack" : "plug"
                title: root.viaServer ? "Основное подключение · Marvin Server"
                     : root.catalogue.link ? "Прямое подключение · резерв" : "Marvin Server"
                subtitle: !root.catalogue.state ? "Получаем состояние подключения…"
                    : root.viaServer ? (root.directReady
                        ? "Прямой туннель выключен. В резерве вызовы и подписки Dot через сервер для этого ПК приостановятся до ручного возврата."
                        : "Прямой туннель не настроен или отключён. Для настройки резерва придётся приостановить вызовы и подписки Dot через сервер для этого ПК.")
                    : root.catalogue.link ? "Вызовы и подписки Dot через сервер для этого ПК приостановлены. Выбор сохранится после перезапуска."
                    : root.paired ? "Доступен только каталог. Для вызовов через сервер повторите сопряжение."
                    : "Подключите этот ПК к серверу. После проверки используйте Marvin Server в ChatGPT для вызовов и подписок Dot."
            }
            MarvinButton {
                objectName: "server-connect"
                Layout.fillWidth: root.compact
                visible: !root.viaServer && !root.catalogue.link
                enabled: !root.working && !!root.catalogue.state
                text: "Подключить сервер"
                variant: "primary"
                onClicked: root.wizard(true)
            }
            MarvinButton {
                objectName: "server-switch"
                Layout.fillWidth: root.compact
                visible: root.viaServer || !!root.catalogue.link
                enabled: !root.working && (root.viaServer || root.catalogue.state === "connected")
                variant: root.viaServer ? "normal" : "primary"
                glyph: root.viaServer ? "plug" : "stack"
                text: root.viaServer ? (root.directReady ? "Включить резерв" : "Настроить резерв")
                    : root.catalogue.problem === "probe" ? "Повторить проверку" : "Вернуться на сервер"
                onClicked: root.request("server_mode", {mode: root.viaServer ? "standalone" : "server"})
            }
        }
        MarvinButton {
            objectName: "server-browse"
            visible: root.paired && !root.viaServer
            enabled: !root.working
            text: root.browsing ? "Настройки прямого туннеля" : "Каталог и связь с сервером"
            variant: "link"
            onClicked: root.browsing = !root.browsing
        }
        Txt {
            Layout.fillWidth: true
            visible: !!text
            color: root.catalogue.problem ? Theme.amber : Theme.muted
            text: root.catalogue.action === "check" ? "Проверяем доступ к этому ПК через сервер…"
                : root.catalogue.action ? "Ждём подтверждения от сервера…"
                : root.catalogue.problem === "upgrade" ? "Для переключения обновите сервер до версии с адресными вызовами."
                : root.catalogue.problem === "catalogue" ? "Не удалось обновить каталог. Показаны последние доступные данные."
                : root.catalogue.problem === "probe" ? "Маршрут не изменился. Разрешите чтение на ПК и сервере, затем повторите проверку."
                : root.catalogue.problem ? "Сервер не подтвердил действие. Проверьте состояние подключения."
                : root.catalogue.link && !root.viaServer && root.catalogue.state !== "connected"
                    ? "Возврат станет доступен после восстановления связи с сервером."
                : ""
        }
    }
    ConnectionPage { Layout.fillWidth: true; visible: !root.showServer && !root.pairing; enabled: !root.working }
    Loader {
        id: wizardPage
        active: root.pairing
        visible: active
        Layout.fillWidth: true
        sourceComponent: Component { ServerPairing { bridge: root } }
    }
    Loader {
        active: root.showServer && !root.pairing && root.paired
        visible: active
        Layout.fillWidth: true
        sourceComponent: Component { ServerTools { bridge: root } }
    }
    Txt {
        visible: !!text
        Layout.fillWidth: true
        text: root.problem
        color: Theme.danger
        Accessible.role: Accessible.AlertMessage
    }
}
