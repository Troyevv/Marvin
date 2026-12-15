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
    property bool submitted: false
    function edit() {
        edited = true;
        submitted = false;
    }
    readonly property bool installed: !!panel.state.onboarding?.installed || !!panel.prTestLabel
    readonly property bool changingRecipient: installed && !!panel.state.settings?.tunnel_id &&
        tunnelId.text.trim() !== panel.state.settings.tunnel_id
    property string savedSignature: ""
    property string mode: "direct"
    function fill() {
        const check = panel.state.connection_check;
        const s = check?.state === "error" && check.client_path
            ? Object.assign({}, panel.state.settings, {route: check.route, client_path: check.client_path})
            : panel.state.settings;
        if (!s || !s.route || edited || savedSignature === JSON.stringify(s))
            return;
        mode = s.route.mode;
        host.text = s.route.host;
        port.text = String(s.route.port);
        tunnelId.text = s.tunnel_id;
        managed.checked = s.client_path === "@marvin";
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
        function onConnectionChecking() {
            if (connection.submitted) {
                key.clear();
                connection.edited = true;
            }
        }
        function onConnectionSaved() {
            if (connection.submitted) {
                key.clear();
                connection.submitted = false;
                connection.edited = false;
                connection.savedSignature = "";
                connection.fill();
            }
        }
        function onSelectedFile(path) {
            managed.checked = false;
            client.text = path;
            connection.edit();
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
            onTextEdited: connection.edit()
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
            onTextEdited: connection.edit()
            objectName: "connection-key"
            Layout.fillWidth: true
            placeholderText: "Ключ туннеля · пусто для сохранённого ключа"
            echoMode: TextInput.Password
            Accessible.name: "Ключ туннеля"
        }
        Disclosure {
            expanded: (panel.state.settings?.route?.mode || "direct") !== "direct"
            Layout.fillWidth: true
            title: "Маршрут и прокси"
            GridLayout {
                Layout.fillWidth: true
                columns: connection.width < 600 ? 1 : 3
                uniformCellWidths: true
                columnSpacing: 8
                Repeater {
                    model: [["direct", "Напрямую", "Без прокси"], ["http", "HTTP-прокси", "Через HTTP(S)"], ["socks5", "SOCKS5", "Локальный прокси"]]
                    MarvinButton {
                        id: route
                        required property var modelData
                        objectName: "connection-route-" + modelData[0]
                        Layout.fillWidth: true
                        Layout.minimumHeight: Math.max(82, contentItem.implicitHeight + 20)
                        padding: 10
                        horizontalPadding: 10
                        text: modelData[1]
                        selected: connection.mode === modelData[0]
                        Accessible.role: Accessible.RadioButton
                        Accessible.checked: selected
                        Accessible.description: modelData[2]
                        background: Rectangle {
                            radius: 12
                            color: route.down ? Theme.pressed : route.selected ? Theme.selected :
                                   route.hovered ? Theme.hover : Theme.surface
                            border.color: route.selected || route.visualFocus ? Theme.blue : Theme.border
                            border.width: route.visualFocus ? 2 : 1
                        }
                        contentItem: ColumnLayout {
                            spacing: 2
                            Txt {
                                Layout.fillWidth: true
                                text: route.text
                                color: Theme.blue
                                size: 14
                            }
                            Txt {
                                Layout.fillWidth: true
                                text: route.modelData[2]
                                color: Theme.muted
                                size: 12
                            }
                        }
                        onClicked: {
                            connection.edit();
                            connection.mode = modelData[0];
                        }
                    }
                }
            }
            RowLayout {
                visible: connection.mode !== "direct"
                Layout.fillWidth: true
                Entry {
                    id: host
                    onTextEdited: connection.edit()
                    objectName: "connection-host"
                    Layout.fillWidth: true
                    placeholderText: "Адрес прокси"
                }
                Entry {
                    id: port
                    onTextEdited: connection.edit()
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
            CheckBox {
                id: managed
                palette.windowText: Theme.text
                objectName: "connection-managed"
                text: "Проверенный клиент Marvin 0.0.21"
                onToggled: connection.edit()
            }
            RowLayout {
                Layout.fillWidth: true
                Entry {
                    id: client
                    enabled: !managed.checked
                    onTextEdited: connection.edit()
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
                    connection.submitted = true;
                    const fields = {
                        tunnel_id: tunnelId.text.trim(),
                        client_path: managed.checked ? "@marvin" : (client.text.trim() || "tunnel-client"),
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
