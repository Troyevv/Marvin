import QtQuick
import QtQuick.Layouts

ColumnLayout {
    spacing: 9
    readonly property var timing: panel.connectionTiming || ({})
        Repeater {
            model: [
                ["Локальный MCP", panel.state.mcp === "listening" ? "Доступен" : "Ожидание"],
                ["Управляемый клиент", Theme.status(shell.tunnel.process)],
                ["Версия клиента", shell.tunnel.client_version || "—"],
                ["Маршрут", Theme.status(panel.state.settings?.route?.mode)],
                ["Автоподключение", panel.state.settings?.connect_at_start ? "Включено" : "Выключено"],
                ["Диагностический endpoint", shell.tunnel.admin_probe || "—"],
                ["PID клиента", shell.tunnel.pid || "—"],
                ["Адрес прокси", panel.state.settings?.route?.mode === "direct" ? "Напрямую" : (panel.state.settings?.route?.host || "") + ":" + (panel.state.settings?.route?.port || "")],
                ["Порт прокси", Theme.status(shell.tunnel.proxy)],
                ["Удалённый транспорт", shell.connectionLabel],
                ["Успешный опрос OpenAI", Theme.observationTime(shell.tunnel.last_transport_poll)],
                ["Обращение ChatGPT", shell.tunnel.last_remote_request ? "Получено" : "Пока не поступало"],
                ["Ответ диагностики клиента", Theme.status(shell.tunnel.control_plane)],
                ["Готовность клиента", Theme.status(shell.tunnel.client_readiness)],
                ["Проверка MCP клиентом", Theme.status(shell.tunnel.mcp_probe)],
                ["Результат последнего запроса", Theme.outcome(shell.tunnel.last_remote_outcome)],
                ["ID последнего запроса", shell.tunnel.last_remote_request_id || "—"],
                ["Успешный удалённый вызов", Theme.observationTime(shell.tunnel.last_remote_call)],
                ["Успешный вызов Gateway любого клиента", Theme.observationTime(panel.state.last_call)]
            ]
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: modelData[0]
                value: modelData[1]
            }
        }
        Pair {
            visible: timing.ui !== undefined
            Layout.fillWidth: true
            label: timing.reused ? "Текущее соединение проверено" : "Последняя проверка"
            value: visible ? (timing.ui - timing.click) + " мс" : ""
        }
        MarvinButton {
            visible: timing.ui !== undefined
            text: "Копировать замеры подключения"
            variant: "link"
            onClicked: panel.copy(JSON.stringify(timing))
        }
        Txt {
            visible: !!shell.tunnel.notice
            Layout.fillWidth: true
            text: shell.tunnel.notice || ""
            color: Theme.muted
        }
}
