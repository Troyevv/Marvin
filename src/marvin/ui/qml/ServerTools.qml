import QtQuick
import QtQuick.Layouts
import "."

GridLayout {
    id: tools
    required property var bridge
    readonly property var view: bridge.catalogue
    readonly property bool connected: view.state === "connected"
    readonly property bool blocked: ["host", "device", "access", "profile"].includes(view.reason)
    readonly property string notice: {
        switch (view.reason) {
        case "host": return "Ключ хоста изменился. Проверьте сервер и повторите сопряжение."
        case "device": return "ID сервера изменился. Проверьте сервер и повторите сопряжение."
        case "access": return "Сервер отклонил доступ. Проверьте регистрацию компьютера и часы обеих машин. Повторите сопряжение."
        case "profile": return "Не удалось открыть сохранённое подключение в этом профиле Windows."
        case "openssh": return "Установите компонент Windows «Клиент OpenSSH». Повторная попытка произойдёт автоматически."
        }
        if (connected) return ""
        if (view.state === "connecting") return "Проверяем соединение и получаем каталог…"
        if (view.state === "reconnecting") return "Восстанавливаем подключение…"
        return (view.state === "degraded" ? "Сервер пока не может предоставить каталог. " : "") +
            "Автоматическое переподключение · интервал " + view.retry + " с. Локальные модули работают."
    }
    function choose(device) {
        bridge.device = device
        bridge.query = ""
        search.text = ""
        bridge.page = 0
        bridge.read(false)
    }
    readonly property var rows: view.devices || []
    readonly property var profiles: view.profiles || ({})
    readonly property var owners: Object.keys(profiles)
    readonly property string mine: rows.find(row => row.device_id === view.client_id)?.profile_id || ""
    property string selection: ""
    readonly property string group: selection === "all" || selection === "shared" || owners.includes(selection)
        ? selection : mine || "all"
    readonly property var filtered: rows.filter(row => group === "all" ||
        (group === "shared" ? !!row.shared : row.profile_id === group))
    readonly property var choices: ["all", "shared"].concat(owners)
    component Measurements: ColumnLayout {
        id: pane
        required property string device
        readonly property var view: tools.view.metrics?.[device] || null
        readonly property var sample: view?.latest || ({})
        readonly property var points: view?.trend || []
        readonly property var labels: ({
            battery: "Заряд", cpu: "CPU", gpu: "GPU", ram: "Память", disk: "Диск",
            battery_c: "Батарея", cpu_c: "Процессор", gpu_c: "Видеокарта",
            rx_bps: "Загрузка", tx_bps: "Отправка", disk_read_bps: "Чтение", disk_write_bps: "Запись"
        })
        readonly property var keys: Object.keys(labels).filter(k => points.some(p => p && p[k] != null))
        readonly property string field: keys[choice.currentIndex] || keys[0] || ""
        readonly property var values: points.filter(p => p && p[field] != null).map(p => p[field])
        readonly property real ceiling: Math.max(field.endsWith("_bps") ? 1 : 100, ...values)
        function format(k, n) {
            if (n == null) return "—"
            if (k.endsWith("_bps")) return n >= 1048576 ? (n / 1048576).toFixed(1) + " МБ/с" : (n / 1024).toFixed(1) + " КБ/с"
            return Math.round(n) + (k.endsWith("_c") ? " °C" : "%")
        }
        Layout.fillWidth: true
        visible: !!view && tools.connected && bridge.viaServer
        spacing: 6
        Txt {
            Layout.fillWidth: true
            color: pane.view?.fresh ? Theme.blue : Theme.muted
            text: Object.keys(pane.labels).filter(k => pane.sample[k] != null)
                .map(k => pane.labels[k] + " " + pane.format(k, pane.sample[k])).join(" · ")
        }
        Txt {
            Layout.fillWidth: true
            color: Theme.muted
            size: 13
            text: [pane.sample.charging ? "Зарядка" : "",
                   ({wifi:"Wi-Fi", mobile:"Мобильная сеть", vpn:"VPN", other:"Другая сеть", offline:"Нет сети"})[pane.sample.network],
                   pane.sample.observed ? (pane.view?.fresh ? "Измерено " : "Последний замер ") +
                       Qt.formatDateTime(new Date(pane.sample.observed * 1000), "dd.MM HH:mm") : ""].filter(Boolean).join(" · ")
        }
        Disclosure {
            Layout.fillWidth: true
            title: "История за 7 дней"
            objectName: "history-" + pane.device
            visible: pane.keys.length > 0
            Choice {
                id: choice
                Layout.fillWidth: true
                Accessible.name: "Показатель"
                model: pane.keys.map(k => pane.labels[k])
            }
            Row {
                id: graph
                Layout.fillWidth: true
                Layout.preferredHeight: 64
                spacing: 2
                Repeater {
                    model: pane.points
                    delegate: Rectangle {
                        required property var modelData
                        readonly property var reading: modelData?.[pane.field]
                        width: Math.max(1, (graph.width + 2) / Math.max(1, pane.points.length) - 2)
                        height: reading == null ? 1 : 3 + 61 * Math.max(0, reading / pane.ceiling)
                        y: 64 - height
                        radius: 2
                        color: reading == null ? Theme.border : Theme.blue
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Txt { text: "7 дней назад"; color: Theme.muted; size: 13 }
                Item { Layout.fillWidth: true }
                Txt { text: "Сейчас"; color: Theme.muted; size: 13 }
            }
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                size: 13
                text: {
                    if (!pane.values.length) return ""
                    const low = Math.min(...pane.values), high = Math.max(...pane.values)
                    const range = low === high ? pane.format(pane.field, high) :
                        "От " + pane.format(pane.field, low) + " до " + pane.format(pane.field, high)
                    return range + " · последний замер каждых 6 ч. Пробелы означают отсутствие данных."
                }
            }
        }
    }
    property bool removing: false
    property bool revoking: false
    columns: bridge.compact ? 1 : 2
    columnSpacing: 18
    rowSpacing: 16

    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 350
        Layout.alignment: Qt.AlignTop
        spacing: 15
        RowLayout {
            Layout.fillWidth: true
            Glyph { symbol: "stack"; color: Theme.blue; Layout.preferredWidth: 34; Layout.preferredHeight: 34 }
            ColumnLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "Marvin Server"; size: 14; color: Theme.muted }
                Txt {
                    Layout.fillWidth: true
                    text: tools.view.label === "Marvin Server" ? "Каталог сервера" : (tools.view.label || "")
                    strong: true
                    size: 19
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: "Состояние" }
            Badge {
                objectName: "server-state"
                text: Theme.serverStatus(tools.view.state)
                ink: tools.connected ? Theme.green : tools.blocked ? Theme.danger : Theme.amber
            }
        }
        Txt {
            Layout.fillWidth: true
            text: tools.view.observed_at ? "Обновлено · " + Theme.observationTime(tools.view.observed_at) : "Снимка пока нет"
            size: 14
            color: Theme.muted
        }
        Txt {
            Layout.fillWidth: true
            text: bridge.viaServer ? "Локальный туннель приостановлен. Локальные модули работают."
                                   : "Открыт каталог. Прямой туннель работает по прежним настройкам."
            color: Theme.muted
            size: 14
        }
        MarvinButton {
            objectName: "server-portal"
            visible: !!tools.view.portal && tools.connected
            enabled: !bridge.working
            text: tools.view.action === "portal" ? "Открываем портал…" : "Портал Marvin ↗"
            glyph: "stack"
            onClicked: bridge.request("server_portal")
        }
        Txt {
            visible: tools.view.problem === "portal"
            Layout.fillWidth: true
            color: Theme.amber
            text: "Не удалось открыть портал. Проверьте подключение и браузер."
        }
        MarvinButton {
            text: "Разрешения"
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.settingsTab = 1
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: bridge.viaServer
            readonly property var summary: tools.view.server_watch
            id: dotServer
            StatusLabel {
                Layout.fillWidth: true
                glyph: "pulse"
                label: !dotServer.summary ? "Dot · нет доступа к серверной сводке"
                    : dotServer.summary.paused ? "Dot · пауза на обслуживание"
                    : !tools.connected ? "Dot · данные устарели"
                    : dotServer.summary.subscribed ? "Dot · сервер подключён" : "Dot · ожидаем подписку сервера"
            }
            Txt {
                Layout.fillWidth: true
                visible: !!dotServer.summary?.facts
                text: dotServer.summary?.facts ? "Наблюдение · " + Theme.observationTime(dotServer.summary.facts.observed * 1000) : ""
                color: Theme.muted
                size: 14
            }
            MarvinButton {
                text: "Инициатива Dot"
                variant: "link"
                onClicked: shell.go("modules", "dot", 4)
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
        Disclosure {
            id: remote
            Layout.fillWidth: true
            title: "Подтверждения с телефона"
            readonly property var data: tools.view.phone_access || ({})
            visible: !!data.trusted || (bridge.viaServer && tools.connected && !!tools.mine)
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                text: remote.data.trusted ? "Доверенный телефон · " + remote.data.trusted.slice(0,12)
                    : "В Marvin на телефоне откройте «Задачи → Доступ». Сверьте код. Телефон сможет читать и подтверждать команды этого ПК и выдавать доступ на 2 часа. Для повышения прав останется UAC."
            }
            Repeater {
                model: remote.data.trusted ? [] : remote.data.phones || []
                delegate: ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; text: modelData.label + " · " + modelData.pin.slice(0,12) }
                    MarvinButton {
                        text: "Доверять телефону"
                        enabled: !bridge.working
                        onClicked: bridge.request("server_phone", {pin: modelData.pin, enable:true})
                    }
                }
            }
            MarvinButton {
                text: "Отозвать доверие"
                visible: !!remote.data.trusted
                enabled: !bridge.working
                onClicked: bridge.request("server_phone", {pin:remote.data.trusted, enable:false})
            }
        }
        SectionTitle { Layout.fillWidth: true; title: "Мои устройства" }
        Choice {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: 220
            objectName: "server-profile"
            Accessible.name: "Устройства семьи"
            model: ["Все устройства", "Общие устройства"].concat(tools.owners.map(owner =>
                (owner === tools.mine ? "Мои · " : "") + tools.profiles[owner]))
            currentIndex: Math.max(0, tools.choices.indexOf(tools.group))
            enabled: !bridge.working
            onActivated: index => {
                tools.selection = tools.choices[index]
                if (bridge.device) tools.choose("")
            }
        }
        Card {
            Layout.fillWidth: true
            visible: tools.group === "shared" || tools.group === "all"
            pad: 12
            spacing: 6
            Txt { Layout.fillWidth: true; strong: true; text: tools.view.label || "Marvin Server" }
            Txt {
                Layout.fillWidth: true
                color: tools.connected ? Theme.green : Theme.muted
                text: "Linux · Общий · " + Theme.serverStatus(tools.view.state)
            }
            Measurements { device: tools.view.server_id || "" }
            MarvinButton {
                text: bridge.device ? "Открыть каталог" : "Каталог открыт"
                enabled: !bridge.busy && !!bridge.device
                variant: "link"
                onClicked: tools.choose("")
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !tools.filtered.length && tools.owners.includes(tools.group)
            color: Theme.muted
            text: "К профилю пока не привязаны устройства."
        }
        Repeater {
            model: tools.filtered
            delegate: Card {
                required property var modelData
                Layout.fillWidth: true
                pad: 12
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; strong: true; text: modelData.label }
                    Badge {
                        objectName: "server-this-device"
                        visible: modelData.device_id === tools.view.client_id
                        text: "Это устройство"
                        ink: Theme.blue
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.muted
                    text: (modelData.kind === "windows" || !modelData.kind ? "Windows"
                        : modelData.kind === "tv" ? "Android TV" : modelData.kind === "tablet" ? "Android · планшет" : "Android")
                        + " · " + (modelData.shared ? "Общее" : tools.profiles[modelData.profile_id] || "Без профиля")
                }
                Txt {
                    Layout.fillWidth: true
                    color: bridge.viaServer && tools.connected && modelData.online ? Theme.green : Theme.muted
                    text: !tools.connected || !bridge.viaServer ? "Последний снимок" : modelData.online ?
                        "В сети · инструментов " + modelData.tools : "Нет связи"
                }
                Measurements { device: modelData.device_id }
                MarvinButton {
                    text: bridge.device === modelData.device_id ? "Каталог открыт" : "Открыть каталог"
                    variant: "link"
                    objectName: "server-catalogue-" + modelData.device_id
                    enabled: !bridge.busy && modelData.online && bridge.device !== modelData.device_id
                    onClicked: tools.choose(modelData.device_id)
                }
                Disclosure {
                    Layout.fillWidth: true
                    title: "Сведения"
                    Txt { Layout.fillWidth: true; text: modelData.device_id; size: 13 }
                    Txt { Layout.fillWidth: true; text: modelData.last_seen ? Theme.observationTime(modelData.last_seen) : "Ещё не подключалось"; size: 13 }
                }
            }
        }
        Disclosure {
            Layout.fillWidth: true
            title: "Технические сведения"
            objectName: "server-details"
            Txt { Layout.fillWidth: true; text: "ID сервера"; size: 14; color: Theme.muted }
            Txt { Layout.fillWidth: true; text: tools.view.server_id || "—"; size: 14 }
            Txt { Layout.fillWidth: true; text: "Этот компьютер · " + (tools.view.client || "—"); size: 14; color: Theme.muted }
            Txt { Layout.fillWidth: true; text: tools.view.client_id || "—"; size: 14 }
        }
        Disclosure {
            Layout.fillWidth: true
            title: "Настройки связи"
            objectName: "server-settings"
            expanded: tools.blocked
            onExpandedChanged: { tools.removing = false; tools.revoking = false }
            Entry {
                id: rename
                Layout.fillWidth: true
                visible: !!tools.view.link
                placeholderText: "Новое имя этого ПК"
                maximumLength: 48
            }
            MarvinButton {
                visible: !!tools.view.link
                enabled: !!rename.text.trim() && tools.connected && !bridge.working
                text: "Изменить имя"
                onClicked: bridge.request("server_rename", {label: rename.text.trim()})
            }
            Txt {
                Layout.fillWidth: true
                visible: bridge.viaServer
                text: "Для отвязки переключитесь на резерв. Если связи нет, отзовите доступ в консоли сервера."
                size: 14
                color: Theme.muted
            }
            MarvinButton {
                text: "Повторить сопряжение"
                visible: !tools.removing && !bridge.viaServer
                enabled: !bridge.working
                onClicked: bridge.wizard(true)
            }
            MarvinButton {
                visible: !!tools.view.link && !tools.removing && !bridge.viaServer
                text: tools.revoking ? "Подтвердить отзыв" : "Отвязать устройство"
                variant: "danger"
                enabled: tools.connected && !bridge.working
                onClicked: {
                    if (tools.revoking) bridge.request("server_revoke")
                    tools.revoking = !tools.revoking
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: tools.revoking
                color: Theme.amber
                text: "Сервер отзовёт доступ этого ПК. Профиль и данные сохранятся."
            }
            MarvinButton {
                visible: tools.revoking
                text: "Отмена"
                onClicked: tools.revoking = false
            }
            MarvinButton {
                objectName: "server-remove"
                visible: !tools.removing && !tools.revoking && !bridge.viaServer
                text: "Удалить локальную связь"
                variant: "danger"
                onClicked: tools.removing = true
            }
            Txt {
                visible: tools.removing
                Layout.fillWidth: true
                color: Theme.amber
                text: "Удалить подключение и снимок только на этом ПК? Доступ на сервере останется действующим."
            }
            RowLayout {
                visible: tools.removing
                MarvinButton {
                    objectName: "server-forget"
                    enabled: !bridge.busy
                    text: "Удалить"
                    variant: "danger"
                    onClicked: bridge.request("server_forget")
                }
                MarvinButton { text: "Отмена"; onClicked: tools.removing = false }
            }
        }
    }

    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 700
        Layout.alignment: Qt.AlignTop
        spacing: 14
        MarvinButton {
            visible: !!bridge.device
            objectName: "server-catalogue-back"
            text: "К каталогу сервера"
            variant: "link"
            enabled: !bridge.busy
            onClicked: tools.choose("")
        }
        RowLayout {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: bridge.device ? "Инструменты устройства" : "Инструменты сервера"
                subtitle: "Источник · " + (bridge.device ? (tools.view.source || "Нет связи") : tools.view.label || "Marvin Server")
            }
            MarvinButton {
                objectName: "server-refresh"
                glyph: "arrows-clockwise"
                spinning: !!tools.view.refreshing || ["connecting", "reconnecting"].includes(tools.view.state)
                enabled: !spinning && !tools.blocked && !bridge.busy
                text: spinning ? "Обновление" : "Обновить"
                onClicked: bridge.read(true)
            }
        }
        Rectangle {
            visible: !tools.connected
            Layout.fillWidth: true
            implicitHeight: message.implicitHeight + 24
            radius: 8
            color: Qt.rgba(message.color.r, message.color.g, message.color.b, .06)
            border.color: Qt.rgba(message.color.r, message.color.g, message.color.b, .28)
            Txt {
                id: message
                anchors.fill: parent
                anchors.margins: 12
                objectName: "server-notice"
                color: tools.blocked ? Theme.danger : Theme.amber
                text: (tools.view.observed_at ? "Показан устаревший снимок. " : "") + tools.notice
            }
        }
        Entry {
            id: search
            visible: !!tools.view.total
            objectName: "server-search"
            Layout.fillWidth: true
            maximumLength: 100
            placeholderText: "Поиск по названию, описанию или имени инструмента"
            Accessible.name: "Поиск по каталогу"
            onTextChanged: debounce.restart()
            Timer {
                id: debounce
                interval: 180
                onTriggered: {
                    if (bridge.busy) { restart(); return }
                    bridge.query = search.text
                    bridge.page = 0
                    bridge.read(false)
                }
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !tools.view.count && !!tools.view.observed_at
            text: tools.view.unavailable ? "Каталог выбранного устройства недоступен." : tools.view.total ? "Ничего не найдено. Измените запрос." : "В каталоге пока нет доступных инструментов."
            color: Theme.muted
        }
        Repeater {
            model: tools.view.items || []
            delegate: ColumnLayout {
                id: row
                required property var modelData
                property bool opened: false
                Layout.fillWidth: true
                spacing: 9
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        Txt { Layout.fillWidth: true; text: row.modelData.title; strong: true; size: 16 }
                        Txt {
                            Layout.fillWidth: true
                            size: 14
                            color: Theme.muted
                            text: row.modelData.description
                            maximumLineCount: row.opened ? 100 : 2
                            elide: Text.ElideRight
                        }
                    }
                    Badge {
                        text: row.modelData.effect === "read" ? "Чтение" : "Изменение"
                        ink: row.modelData.effect === "read" ? Theme.green : Theme.amber
                    }
                    MarvinButton {
                        variant: "link"
                        hint: (row.opened ? "Свернуть " : "Подробнее · ") + row.modelData.title
                        glyph: row.opened ? "caret-down" : "caret-right"
                        onClicked: row.opened = !row.opened
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: row.opened
                    size: 14
                    text: row.modelData.name + "\nПрава · " + row.modelData.permissions.join(", ") +
                          "\nПараметры · " + (row.modelData.inputs.join(", ") || "нет")
                }
            }
        }
        RowLayout {
            visible: bridge.page > 0 || !!tools.view.more
            Layout.fillWidth: true
            MarvinButton {
                enabled: !bridge.busy && bridge.page > 0
                glyph: "caret-left"
                hint: "Предыдущая страница"
                onClicked: { bridge.page--; bridge.read(false) }
            }
            Txt { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: "Страница " + (bridge.page + 1) + " · всего " + tools.view.count }
            MarvinButton {
                enabled: !bridge.busy && !!tools.view.more
                glyph: "caret-right"
                hint: "Следующая страница"
                onClicked: { bridge.page++; bridge.read(false) }
            }
        }
    }
}
