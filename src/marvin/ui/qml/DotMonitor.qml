import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: monitor
    objectName: "dotMonitoring"
    spacing: 18
    enabled: !panel.dotSaving
    property int tab: 0
    readonly property var snapshot: panel.dot
    readonly property var p: snapshot.preferences || ({})
    function save(key, value) {
        let patch = {};
        patch[key] = value;
        panel.dotAction("settings", "", patch);
    }
    Component.onCompleted: panel.dotAction("read", "", {})
    Heading {
        Layout.fillWidth: true
        title: "Dot и мониторинг"
        subtitle: "Локальные правила, разрешения и публикации"
        Switcher {
            label: "Включить модуль Dot"
            checked: shell.modules.some(m => m.name === "dot" && m.state === "running")
            enabled: !panel.action
            onClicked: panel.module("dot", !shell.modules.some(m => m.name === "dot" && m.state === "running"))
        }
    }
    Flow {
        Layout.fillWidth: true
        Layout.preferredHeight: childrenRect.height
        spacing: 5
        Repeater {
            model: ["Мониторинг", "Брифинг", "Доступ", "Запросы"]
            MarvinButton {
                required property int index
                required property string modelData
                selected: index === monitor.tab
                text: modelData
                onClicked: monitor.tab = index
            }
        }
    }
    Card {
        visible: monitor.tab === 0
        Layout.fillWidth: true
        SettingRow {
            Layout.fillWidth: true
            title: "Локальный мониторинг"
            description: "Загрузка памяти и доступность журнала EDGPT. Правила работают при выключенном Dot."
            Switcher {
                label: "Мониторинг"
                checked: !!monitor.p.monitoring
                onClicked: monitor.save("monitoring", !monitor.p.monitoring)
            }
        }
        Repeater {
            model: ["system", "edgpt"]
            Pair {
                required property string modelData
                Layout.fillWidth: true
                label: Categories.labels[modelData]
                value: ({
                        running: "Счётчик памяти",
                        available: "Журнал доступен",
                        unavailable: "Журнал недоступен",
                        unknown: "Ожидание наблюдения",
                        degraded: "Ошибка источника",
                        stopped: "Выключен"
                    })[monitor.snapshot.sources?.[modelData]] || "Нет данных"
            }
        }
        Txt {
            text: "Критическое предупреждение о памяти"
            size: 18
            strong: true
            Layout.fillWidth: true
        }
        Repeater {
            model: [["threshold", "Порог загрузки, %", 1, 100], ["hysteresis", "Снижение для сброса, п. п.", 1, 50], ["duration", "Длительность превышения, с", 0, 3600], ["cooldown", "Интервал между предупреждениями, с", 30, 86400]]
            SettingRow {
                required property var modelData
                Layout.fillWidth: true
                title: modelData[1]
                SpinBox {
                    from: modelData[2]
                    to: modelData[3]
                    editable: true
                    value: monitor.p.rule?.[modelData[0]] ?? from
                    onValueModified: {
                        let rule = Object.assign({}, monitor.p.rule);
                        rule[modelData[0]] = value;
                        monitor.save("rule", rule);
                    }
                }
            }
        }
        SettingRow {
            Layout.fillWidth: true
            title: "Тихие часы"
            description: "Местное время. Одинаковые границы отключают интервал."
            SpinBox {
                from: 0
                to: 23
                value: monitor.p.quiet_start ?? 22
                Accessible.name: "Начало"
                onValueModified: monitor.save("quiet_start", value)
            }
            SpinBox {
                from: 0
                to: 23
                value: monitor.p.quiet_end ?? 7
                Accessible.name: "Окончание"
                onValueModified: monitor.save("quiet_end", value)
            }
        }
        SettingRow {
            Layout.fillWidth: true
            title: "Последний показ удалённого уведомления"
            description: monitor.snapshot.last_displayed ? Categories.stamp(monitor.snapshot.last_displayed) : "Подтверждений пока нет"
            MarvinButton {
                text: "История"
                onClicked: shell.go("history")
            }
        }
        Txt {
            text: "Последние события"
            size: 18
            strong: true
        }
        Repeater {
            model: monitor.snapshot.events || []
            SettingRow {
                required property var modelData
                Layout.fillWidth: true
                title: modelData.summary
                description: Categories.stamp(modelData.observed_at) + " · " + modelData.source + " · " + ({
                        fresh: "Свежие данные",
                        stale: "Устарело",
                        unknown: "Время неизвестно"
                    })[modelData.freshness] + " · " + modelData.event_id
            }
        }
        MarvinButton {
            text: "Создать тестовое событие"
            enabled: !!monitor.p.monitoring
            onClicked: panel.dotAction("test", "", {})
        }
    }
    Card {
        Layout.fillWidth: true
        visible: monitor.tab === 1
        SettingRow {
            Layout.fillWidth: true
            title: "Брифинг при открытии"
            Switcher {
                label: "Показ брифинга"
                checked: !!monitor.p.briefing
                onClicked: monitor.save("briefing", !monitor.p.briefing)
            }
        }
        SettingRow {
            Layout.fillWidth: true
            title: "Частота"
            Choice {
                model: ["Раз в день", "Каждое открытие", "Только новый"]
                currentIndex: ["daily", "always", "new"].indexOf(monitor.p.frequency)
                onActivated: index => monitor.save("frequency", ["daily", "always", "new"][index])
            }
        }
        SettingRow {
            Layout.fillWidth: true
            title: "Ожидание публикации, с"
            SpinBox {
                from: 0
                to: 15
                value: monitor.p.wait_seconds ?? 3
                onValueModified: monitor.save("wait_seconds", value)
            }
        }
        MarvinButton {
            text: "Открыть брифинг"
            onClicked: shell.openBriefing()
        }
    }
    Card {
        visible: monitor.tab === 1 || monitor.tab === 2
        Layout.fillWidth: true
        Txt {
            text: monitor.tab === 1 ? "Карточки в брифинге" : "Категории, разрешённые для MCP"
            strong: true
            size: 18
            Layout.fillWidth: true
        }
        Repeater {
            model: Object.keys(Categories.labels)
            SettingRow {
                required property string modelData
                Layout.fillWidth: true
                title: Categories.labels[modelData]
                Switcher {
                    readonly property string key: monitor.tab === 1 ? "categories" : "allowed"
                    readonly property var values: monitor.p[key] || []
                    label: Categories.labels[modelData]
                    checked: values.includes(modelData)
                    onClicked: monitor.save(key, values.includes(modelData) ? values.filter(c => c !== modelData) : values.concat([modelData]))
                }
            }
        }
    }
    Card {
        visible: monitor.tab === 2
        Layout.fillWidth: true
        Txt {
            text: "Разрешения Gateway"
            strong: true
            size: 18
        }
        Txt {
            text: "Политика общая для клиентов этого MCP. Передача каждого тестового PNG требует локального решения."
            color: Theme.muted
            Layout.fillWidth: true
        }
        Repeater {
            model: ["dot_read", "dot_publish", "dot_notify", "dot_events", "dot_image"]
            GrantRow {
                required property string modelData
                grantName: modelData
                Layout.fillWidth: true
            }
        }
    }
    Card {
        visible: monitor.tab === 3
        Layout.fillWidth: true
        Txt {
            text: "Запрос с этого устройства"
            size: 18
            strong: true
        }
        Txt {
            Layout.fillWidth: true
            color: Theme.muted
            text: monitor.snapshot.subscribed ? "Получатель подписки · " + monitor.snapshot.receiver_host : "Активной подписки MCP Events нет"
        }
        Txt {
            Layout.fillWidth: true
            visible: !!monitor.snapshot.pending_url
            text: "Прямое соединение HTTPS с получателем\n" + (monitor.snapshot.pending_url || "")
        }
        MarvinButton {
            visible: !!monitor.snapshot.pending_url
            text: "Разрешить этот адрес"
            onClicked: panel.dotAction("approve_callback", monitor.snapshot.pending_url, {})
        }
        Entry {
            id: question
            Layout.fillWidth: true
            maximumLength: 500
            placeholderText: "Текст для передачи подписанному получателю"
        }
        MarvinButton {
            text: "Отправить запрос"
            enabled: !!monitor.snapshot.subscribed && !!question.text.trim()
            onClicked: {
                panel.dotAction("request", question.text, {});
                question.clear();
            }
        }
        Repeater {
            model: monitor.snapshot.requests || []
            SettingRow {
                required property var modelData
                Layout.fillWidth: true
                title: modelData.question || modelData.id
                description: (modelData.answer ? modelData.answer + "\n" : "") + (({
                            pending: "Отправка",
                            sent: "Доставлено получателю",
                            answered: "Ответ получен",
                            failed: "Ошибка доставки",
                            interrupted: "Прервано перезапуском",
                            cancelled: "Отменено",
                            expired: "Истекло время ожидания"
                        })[modelData.state] || "") + " · " + modelData.id
                MarvinButton {
                    visible: ["pending", "sent"].includes(modelData.state)
                    text: "Отменить"
                    onClicked: panel.dotAction("cancel", modelData.id, {})
                }
            }
        }
    }
}
