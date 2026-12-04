import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

GridLayout {
    id: connection
    columns: width < 850 ? 1 : 2
    columnSpacing: 20
    rowSpacing: 16
    property bool loaded: false
    property bool edited: false
    readonly property bool installed: !!panel.state.onboarding?.installed
    readonly property bool changingRecipient: installed && !!panel.state.settings?.tunnel_id &&
        tunnelId.text.trim() !== panel.state.settings.tunnel_id
    property string savedSignature: ""
    property string mode: "direct"
    function fill() {
        const s = panel.state.settings;
        if (!s || !s.route || edited || savedSignature === JSON.stringify(s))
            return;
        mode = s.route.mode;
        host.text = s.route.host;
        port.text = String(s.route.port);
        tunnelId.text = s.tunnel_id;
        client.text = ["tunnel-client", "@marvin"].includes(s.client_path) ? "" : s.client_path;
        savedSignature = JSON.stringify(s);
        loaded = true;
    }
    Component.onCompleted: fill()
    Connections {
        target: panel
        function onChanged() {
            connection.fill();
        }
        function onConnectionSaved() {
            key.clear();
            connection.edited = false;
            connection.savedSignature = "";
        }
        function onSelectedFile(path) {
            client.text = path;
            connection.edited = true;
        }
    }
    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 737
        Layout.alignment: Qt.AlignTop
        spacing: 15
        SectionTitle {
            Layout.fillWidth: true
            title: "Подключение к ChatGPT"
            glyph: "plug"
            subtitle: "Параметры защищённого туннеля"
        }
        Txt {
            text: "Tunnel ID"
            size: 14
            color: Theme.muted
        }
        Entry {
            id: tunnelId
            onTextEdited: connection.edited = true
            objectName: "connection-tunnelId"
            Layout.fillWidth: true
            placeholderText: "Tunnel ID · tunnel_…"
            Accessible.name: "Tunnel ID"
        }
        Txt {
            text: "Ключ туннеля"
            size: 14
            color: Theme.muted
        }
        Entry {
            id: key
            onTextEdited: connection.edited = true
            objectName: "connection-key"
            Layout.fillWidth: true
            placeholderText: "Ключ туннеля · пусто для сохранённого ключа"
            echoMode: TextInput.Password
            Accessible.name: "Ключ туннеля"
        }
        Disclosure {
            Layout.fillWidth: true; title: "Маршрут и прокси"; expanded: connection.mode !== "direct"
            GridLayout {
                Layout.fillWidth: true
                columns: connection.width < 600 ? 1 : 3
                uniformCellWidths: true
                columnSpacing: 8
                Repeater {
                    model: [["direct", "Напрямую", "Без прокси"], ["http", "HTTP-прокси", "Через HTTP(S)"], ["socks5", "SOCKS5", "Локальный прокси"]]
                    Card {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.minimumHeight: 82
                        pad: 10
                        spacing: 2
                        color: connection.mode === modelData[0] ? "#202638" : Theme.surface
                        border.color: connection.mode === modelData[0] ? Theme.blue : Theme.border
                        MarvinButton {
                            text: modelData[1]
                            variant: "link"
                            typeSize: 14
                            selected: connection.mode === modelData[0]
                            onClicked: {
                                connection.mode = modelData[0];
                                connection.edited = true;
                            }
                        }
                        Txt {
                            text: modelData[2]
                            color: Theme.muted
                            size: 12
                        }
                        TapHandler {
                            onTapped: {
                                connection.mode = modelData[0];
                                connection.edited = true;
                            }
                        }
                    }
                }
            }
            RowLayout {
                visible: connection.mode !== "direct"
                Layout.fillWidth: true
                Entry {
                    id: host
                    onTextEdited: connection.edited = true
                    objectName: "connection-host"
                    Layout.fillWidth: true
                    placeholderText: "Адрес прокси"
                }
                Entry {
                    id: port
                    onTextEdited: connection.edited = true
                    objectName: "connection-port"
                    Layout.preferredWidth: 78
                    placeholderText: "Порт"
                    validator: IntValidator {
                        bottom: 1
                        top: 65535
                    }
                }
            }
        }
        Disclosure {
            Layout.fillWidth: true
            title: "Расположение tunnel-client"
            RowLayout {
                Layout.fillWidth: true
                Entry {
                    id: client
                    onTextEdited: connection.edited = true
                    objectName: "connection-client"
                    placeholderText: "Автоматический подбор клиента"
                    Layout.fillWidth: true
                }
                MarvinButton {
                    glyph: "folder-open"
                    hint: "Выбрать файл клиента"
                    onClicked: panel.browseClient()
                }
            }
        }
        Notice {
            Layout.fillWidth: true
            visible: connection.installed && panel.state.connection_check?.state === "error"
            warning: true; message: panel.state.connection_check?.message || ""
        }
        CheckBox {
            id: replaceRecipient
            visible: connection.changingRecipient
            text: "Сменить туннель и отозвать прежние права и привязки Dot"
            onVisibleChanged: checked = false
        }
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            MarvinButton {
                text: "Проверить маршрут"
                glyph: "arrows-clockwise"
                enabled: !panel.action
                onClicked: panel.testRoute(connection.mode, host.text, Number(port.text))
            }
            MarvinButton {
                objectName: "saveConnection"
                text: "Сохранить и подключить"
                variant: "primary"
                enabled: connection.loaded && !!panel.state.settings && !panel.action && (!connection.changingRecipient || replaceRecipient.checked) && panel.state.connection_check?.state !== "checking"
                onClicked: {
                    const fields = {
                        tunnel_id: tunnelId.text.trim(),
                        client_path: client.text.trim() || (panel.state.settings?.client_path === "@marvin" ? "@marvin" : "tunnel-client"),
                        route: {
                            mode: connection.mode,
                            host: host.text.trim(),
                            port: port.text.trim()
                        },
                        connect_at_start: true
                    };
                    if (connection.installed)
                        panel.connectTunnel(fields, key.text, panel.state.settings?.tunnel_id || "");
                    else
                        panel.connectTunnel(fields, key.text);
                }
            }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        Layout.preferredWidth: 447
        Layout.alignment: Qt.AlignTop
        spacing: 16
        ConnectionStatus {
            detailed: true
        }
    }
}
