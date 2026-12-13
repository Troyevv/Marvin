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
    property bool showChat: false
    property string query: ""
    property int page: 0
    readonly property bool paired: !!catalogue.state && catalogue.state !== "unpaired"
    readonly property bool busy: ticket !== ""
    readonly property bool compact: width < 850
    readonly property bool collapsed: (paired || pairing) && !showChat

    function request(operation, fields) {
        if (busy) return
        problem = ""
        ticket = Date.now().toString() + "-" + Math.random().toString()
        panel.serverRequest(ticket, operation, fields || {})
    }
    function read(refresh) {
        request(refresh ? "server_refresh" : "server_catalogue", {query: query, page: page})
    }
    function wizard(open) {
        pairing = open
        showChat = false
        query = ""
        page = 0
        problem = ""
        if (!open) read(false)
    }
    Component.onCompleted: read(true)
    Connections {
        target: panel
        function onChanged() {
            if (root.pairing || panel.state.server_generation === undefined ||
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
            root.catalogue = result
            root.page = result.page
            if (again && result.generation !== panel.state.server_generation && !root.pairing)
                Qt.callLater(root.read, false)
            if (operation === "server_pair_confirm" || operation === "server_forget") {
                root.pairing = false
                root.showChat = false
                root.query = ""
            }
        }
    }
    Card {
        visible: root.collapsed
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Tile { glyph: "plug" }
            ColumnLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "Подключение к ChatGPT"; strong: true; size: 18 }
                Txt { Layout.fillWidth: true; text: "Локальный туннель · параметры подключения"; color: Theme.muted; size: 14 }
            }
            MarvinButton { text: "Настроить"; glyph: "caret-down"; onClicked: root.showChat = true }
        }
    }
    MarvinButton {
        visible: root.showChat && (root.paired || root.pairing)
        text: "Свернуть настройки ChatGPT"
        variant: "link"
        glyph: "caret-down"
        onClicked: root.showChat = false
    }
    ConnectionPage { Layout.fillWidth: true; visible: !root.collapsed }
    Card {
        visible: !root.paired && !root.pairing
        Layout.fillWidth: true
        GridLayout {
            Layout.fillWidth: true
            columns: root.compact ? 1 : 2
            SectionTitle {
                Layout.fillWidth: true
                glyph: "stack"
                title: "Marvin Server"
                subtitle: root.catalogue.state ? "Просмотр каталога с этого компьютера. Локальный туннель продолжит работать."
                                          : "Получаем состояние подключения…"
            }
            MarvinButton {
                objectName: "server-connect"
                text: "Подключить Marvin Server"
                variant: "primary"
                enabled: !root.busy
                onClicked: root.wizard(true)
            }
        }
    }
    Loader {
        id: wizardPage
        active: root.pairing
        visible: active
        Layout.fillWidth: true
        sourceComponent: Component { ServerPairing { bridge: root } }
    }
    Loader {
        active: !root.pairing && root.paired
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
