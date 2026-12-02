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
        client.text = s.client_path === "tunnel-client" ? "" : s.client_path;
        savedSignature = JSON.stringify(s);
        loaded = true;
    }
    Component.onCompleted: fill()
    Connections {
        target: panel
        function onChanged() {
            connection.fill();
        }
        function onConnectionSaved() { key.clear(); connection.edited = false; connection.savedSignature = ""; }
        function onSelectedFile(path) {
            client.text = path;
            connection.edited = true;
        }
    }
    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 737
        Layout.minimumHeight: 492
        Layout.alignment: Qt.AlignTop
        spacing: 15
        Txt {
            text: "Маршрут подключения"
            size: 17
            strong: true
        }
        Txt {
            text: "Только для канала Marvin. Системные настройки Windows не меняются."
            color: Theme.muted
            Layout.fillWidth: true
        }
        GridLayout {
            Layout.fillWidth: true
            columns: connection.width < 600 ? 1 : 3
            uniformCellWidths: true
            columnSpacing: 8
            Repeater {
                model: [["direct", "Напрямую", "Без прокси"], ["http", "HTTP-прокси", "Через HTTP(S)"], ["socks5", "SOCKS5",
                                                                                                         "Локальный прокси"]]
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
                        onClicked: { connection.mode = modelData[0]; connection.edited = true; }
                    }
                    Txt {
                        text: modelData[2]
                        color: Theme.muted
                        size: 12
                    }
                    TapHandler {
                        onTapped: { connection.mode = modelData[0]; connection.edited = true; }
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
        Pair {
            Layout.fillWidth: true
            label: "Маршрут только для Marvin"
            value: connection.mode === "direct" ? "Напрямую" : connection.mode === "http" ? "HTTP-прокси" : "SOCKS5"
        }
        Notice {
            Layout.fillWidth: true
            message: "Если маршрут недоступен, Marvin покажет ошибку. Автоматического переключения на прямое соединение нет."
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
                enabled: connection.loaded && !!panel.state.settings && !panel.action
                onClicked: {
                    panel.connectTunnel({
                                            tunnel_id: tunnelId.text.trim(),
                                            client_path: client.text.trim() || "tunnel-client",
                                            route: {
                                                mode: connection.mode,
                                                host: host.text.trim(),
                                                port: port.text.trim()
                                            },
                                            connect_at_start: true
                                        }, key.text);
                }
            }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true
        Layout.preferredWidth: 447
        Layout.alignment: Qt.AlignTop
        spacing: 16
        Card {
            Layout.fillWidth: true
            spacing: 14
            SectionTitle {
                Layout.fillWidth: true
                title: "Состояние соединения"
                glyph: "plugs-connected"
            }
            Repeater {
                model: [["Локальный runtime", panel.state.pid ? "Работает" : "Ожидание"], ["Локальный MCP",
                                                                                           panel.state.mcp
                                                                                           === "listening" ? "Доступен" :
                                                                                                             "Ожидание"],
                    ["Проверка прокси", Theme.status(shell.tunnel.proxy)], ["Диагностика клиента", Theme.status(
                                                                                shell.tunnel.control_plane)],
                    ["Процесс клиента", Theme.status(shell.tunnel.process)], ["Готовность", Theme.status(
                                                                                  shell.tunnel.client_readiness)],
                    ["Канал OpenAI", shell.connectionLabel], ["Успешный вызов MCP (любой клиент)", Theme.stamp(panel.state.last_call)], ["Последний удалённый вызов", Theme.stamp(
                                                                  shell.tunnel.last_remote_call)], ["MCP через клиент",
                                                                                                    Theme.status(
                                                                                                        shell.tunnel.mcp_probe)]]
                Pair {
                    required property var modelData
                    Layout.fillWidth: true
                    label: modelData[0]
                    value: modelData[1]
                }
            }
            Notice {
                Layout.fillWidth: true
                visible: !!shell.tunnel.error
                warning: true
                message: shell.tunnel.error || ""
            }
            Txt {
                visible: !!shell.tunnel.notice || !!shell.tunnel.stage
                text: [shell.tunnel.stage, shell.tunnel.notice].filter(Boolean).join("\n")
                Layout.fillWidth: true
                color: Theme.amber
            }
            MarvinButton {
                text: "Отключить туннель"
                glyph: "link-break"
                onClicked: panel.stopAccess()
            }
        }
        Card {
            Layout.fillWidth: true
            spacing: 14
            Layout.minimumHeight: 369
            Txt {
                text: "Secure MCP Tunnel"
                strong: true
                size: 16
            }
            Entry {
                id: tunnelId
                onTextEdited: connection.edited = true
                objectName: "connection-tunnelId"
                Layout.fillWidth: true
                placeholderText: "Tunnel ID · tunnel_…"
                Accessible.name: "Tunnel ID"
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
            Txt {
                text: "Официальный tunnel-client"
                size: 13
                color: Theme.muted
            }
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
            Notice {
                Layout.fillWidth: true
                message: "Ключ хранится отдельно от параметров подключения. Диагностический отчёт содержит только состояние канала."
            }
            MarvinButton {
                text: "Открыть разрешения"
                variant: "link"
                onClicked: shell.go("settings", "", 1)
            }
        }
        Card {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Нативный исполнитель"
                glyph: "shield-check"
            }
            Txt {
                text: panel.state.helper?.message || "Ожидание состояния"
                color: Theme.muted
                Layout.fillWidth: true
            }
            MarvinButton {
                visible: panel.state.helper?.retry || false
                text: "Повторить подготовку"
                onClicked: panel.retryHelper()
            }
        }
    }
}
