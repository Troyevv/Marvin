import QtQuick
import QtQuick.Layouts

Card {
    id: status
    property bool embedded: false
    color: embedded ? "transparent" : Theme.surface
    border.width: embedded ? 0 : 1
    property bool detailed: false
    readonly property var tunnel: shell.tunnel
    readonly property bool denied: tunnel.last_remote_outcome === "permission_denied"
    Behavior on statusInk { ColorAnimation { duration: Theme.motion(status, true); easing.type: Theme.easing } }
    property color statusInk: shell.connectionInk
    readonly property string explanation: {
        if (!panel.state.settings) return "Получаем состояние локального сервиса…";
        if (tunnel.retry_seconds) return "Клиент остановился. Интервал повторного подключения — " + tunnel.retry_seconds + " с.";
        if (shell.channel === "disconnected") return "Туннель остановлен. Чтобы возобновить обмен, подключитесь снова.";
        if (shell.channel === "degraded") return tunnel.error || "Клиент сообщил об ошибке соединения.";
        if (shell.channel === "connecting") return "Клиент устанавливает соединение.";
        if (denied) return "Последний запрос доставлен. Для выполнения требовалось локальное разрешение.";
        if (!panel.state.settings.tunnel_id) return "Для первого подключения укажите Tunnel ID и ключ из ChatGPT.";
        if (tunnel.phase === "connecting") return tunnel.client_readiness === "not_ready" ? "Клиент запущен, проверка готовности ещё не пройдена." : tunnel.last_transport_poll ? "Последний poll устарел. Ожидаем свежий ответ сервиса." : (tunnel.admin_probe || "") + ". Успешный poll пока не зарегистрирован.";
        if (shell.channel === "unknown") return tunnel.last_remote_request
            ? "Новых сведений о канале пока нет. Ниже указано время последнего обращения."
            : "Откройте диагностику, чтобы проверить маршрут и процесс клиента.";
        return tunnel.last_remote_request ? "Канал принимает запросы из ChatGPT." : "Туннель готов принимать запросы. Обращений ChatGPT в этом сеансе ещё не было.";
    }
    Layout.fillWidth: true
    spacing: detailed ? 14 : 8
    pad: embedded ? 0 : detailed ? 20 : 14
    RowLayout {
        Layout.fillWidth: true
        Tile {
            glyph: shell.connected ? "plugs-connected" : shell.channel === "degraded" ? "warning" : "plug"
            ink: status.statusInk
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 3
            Txt {
                text: "Связь с ChatGPT"
                color: Theme.muted
                size: 14
            }
            Txt {
                Layout.fillWidth: true
                text: shell.connectionLabel
                strong: true
                size: 20
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        text: status.explanation
        size: 15
        color: Theme.muted
    }
    Rectangle {
        Layout.fillWidth: true
        visible: status.detailed
        implicitHeight: 1
        color: Theme.border
    }
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: "Последнее обращение"
            size: 14
            color: Theme.muted
            Layout.fillWidth: true
        }
        Txt {
            objectName: "lastRemoteRequest"
            text: status.tunnel.last_remote_request ? Theme.observationTime(status.tunnel.last_remote_request) : "Пока не поступало"
            size: 15
            strong: true
        }
    }
    MarvinButton {
        objectName: "connectionNextAction"
        visible: status.embedded || status.denied || (!status.detailed && !!panel.state.settings?.tunnel_id && !shell.connected)
        text: status.denied ? "Открыть разрешения" : "Диагностика подключения"
        glyph: status.denied ? "shield-check" : "gear-six"
        variant: "normal"
        onClicked: shell.go("settings", "", status.denied ? 1 : 0)
    }
    Disclosure {
        visible: status.detailed
        Layout.fillWidth: true
        title: "Диагностика соединения"
        Repeater {
            model: [
                ["Локальный MCP", panel.state.mcp === "listening" ? "Доступен" : "Ожидание"],
                ["Управляемый клиент", Theme.status(status.tunnel.process)],
                ["Версия клиента", status.tunnel.client_version || "—"],
                ["Маршрут", Theme.status(panel.state.settings?.route?.mode)],
                ["Автоподключение", panel.state.settings?.connect_at_start ? "Включено" : "Выключено"],
                ["Диагностический endpoint", status.tunnel.admin_probe || "—"],
                ["PID клиента", status.tunnel.pid || "—"],
                ["Адрес прокси", panel.state.settings?.route?.mode === "direct" ? "Напрямую" : (panel.state.settings?.route?.host || "") + ":" + (panel.state.settings?.route?.port || "")],
                ["Порт прокси", Theme.status(status.tunnel.proxy)],
                ["Удалённый транспорт", shell.connectionLabel],
                ["Успешный опрос OpenAI", Theme.observationTime(status.tunnel.last_transport_poll)],
                ["Обращение ChatGPT", status.tunnel.last_remote_request ? "Получено" : "Пока не поступало"],
                ["Ответ диагностики клиента", Theme.status(status.tunnel.control_plane)],
                ["Готовность клиента", Theme.status(status.tunnel.client_readiness)],
                ["Проверка MCP клиентом", Theme.status(status.tunnel.mcp_probe)],
                ["Результат последнего запроса", Theme.outcome(status.tunnel.last_remote_outcome)],
                ["ID последнего запроса", status.tunnel.last_remote_request_id || "—"],
                ["Успешный удалённый вызов", Theme.observationTime(status.tunnel.last_remote_call)],
                ["Успешный вызов Gateway любого клиента", Theme.observationTime(panel.state.last_call)]
            ]
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: modelData[0]
                value: modelData[1]
            }
        }
        Txt {
            visible: !!status.tunnel.notice
            Layout.fillWidth: true
            text: status.tunnel.notice || ""
            color: Theme.muted
        }
    }
    Txt {
        visible: !!status.tunnel.stage
        Layout.fillWidth: true
        text: status.tunnel.stage || ""
        color: Theme.blue
    }
    Notice {
        visible: !!status.tunnel.error && shell.channel !== "degraded"
        Layout.fillWidth: true
        warning: true
        message: status.tunnel.error || ""
    }
    MarvinButton {
        visible: status.detailed && (status.tunnel.process === "running" || !!status.tunnel.stage)
        objectName: "disconnectTunnel"
        text: "Отключить и отозвать доступ"
        glyph: "link-break"
        variant: "link"
        enabled: !panel.action
        onClicked: panel.stopAccess()
    }
}
