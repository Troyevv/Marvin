import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    required property bool accessPage
    readonly property var prefs: controller.p
    readonly property string key: accessPage ? "allowed" : "categories"
    readonly property var chosen: (prefs[key] || []).concat(!accessPage && prefs.steam_briefing ? ["steam"] : [], !accessPage && prefs.server_briefing ? ["server"] : [])
    readonly property var catalog: {
        const choices = Object.keys(Categories.labels)
        if (!accessPage) {
            choices.splice(choices.indexOf("system")+1,0,"server")
            choices.push("steam")
        }
        return choices
    }
    readonly property var modes: ["daily", "always", "new"]
    readonly property var frequencies: ["Раз в день", "Каждый полный запуск", "Только новый брифинг"]
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        kicker: page.accessPage ? "Доступ к данным" : "При открытии центра"
        icon: page.accessPage ? "shield-check" : "book-open"
        title: page.accessPage ? (page.chosen.length ? "Выборочная передача" : "Выдача категорий закрыта") : !page.prefs.briefing ? "Брифинг выключен" : page.frequencies[page.modes.indexOf(page.prefs.frequency)] || "Частота не задана"
        detail: page.accessPage ? "Клиенты Gateway получают только разрешённые категории и только с действующим правом." : "После фирменного запуска центр откроет сводку по выбранному правилу."
        DotSignal {
            total: page.catalog.length
            count: page.chosen.length
            caption: page.accessPage ? "разрешено" : "выбрано"
            Layout.preferredWidth: 160
            Layout.preferredHeight: 110
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            Txt {
                text: page.accessPage ? "Разрешённые категории" : "Категории в сводке"
                strong: true
                size: 21
                Layout.fillWidth: true
            }
            Repeater {
                model: page.catalog
                ColumnLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Glyph {
                            symbol: Categories.icons[modelData]
                            color: page.chosen.includes(modelData) ? Theme.blue : Theme.muted
                        }
                        Txt {
                            text: Categories.label(modelData)
                            strong: page.chosen.includes(modelData)
                            Layout.fillWidth: true
                        }
                        Switcher {
                            objectName: "dotCategory-" + modelData
                            label: Categories.label(modelData)
                            checked: page.chosen.includes(modelData)
                            onClicked: if (modelData === "steam")
                                page.controller.save("steam_briefing", !page.prefs.steam_briefing)
                            else if (modelData === "server")
                                page.controller.save("server_briefing", !page.prefs.server_briefing)
                            else page.controller.save(page.key, page.chosen.includes(modelData) ? page.prefs[page.key].filter(c => c !== modelData) : page.prefs[page.key].concat([modelData]))
                        }
                    }
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: !page.accessPage && !!page.prefs.server_briefing
                text: "Dot получит показатели сервера и служб для одной карточки в обычном выпуске. Разрешите сводку для этого ПК на странице владельца сервера."
                color: Theme.muted
            }
            DotSteamAccess {
                Layout.fillWidth: true
                visible: !page.accessPage && !!page.prefs.steam_briefing
            }
            Txt {
                visible: !page.accessPage && !!page.prefs.steam_briefing
                Layout.fillWidth: true
                color: Theme.muted
                text: "Dot готовит карточку Steam по разрешённым данным. Если она недоступна, Marvin показывает локальную сводку. Для цен обновите витрину и желаемое в Steam."
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: page.accessPage ? "key" : "gear-six"
                    color: Theme.blue
                }
                Txt {
                    text: page.accessPage ? "Разрешения Gateway" : "Показ брифинга"
                    strong: true
                    size: 21
                    Layout.fillWidth: true
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: page.accessPage
                text: "Политика общая для клиентов MCP. Передачу каждого тестового изображения вы подтверждаете отдельно."
                color: Theme.muted
            }
            Pair {
                visible: page.accessPage; Layout.fillWidth: true; label: "Чтение настроек через Gateway"
                value: panel.dot.gateway_read_available === true ? "Локальный доступ разрешён" : panel.dot.gateway_read_available === false ? "Доступ закрыт" : "Нет сведений"
            }
            Repeater {
                model: page.accessPage ? ["dot_read", "dot_briefing_read", "dot_publish", "dot_notify", "dot_events", "dot_image"] : []
                GrantRow {
                    required property string modelData
                    grantName: modelData
                    Layout.fillWidth: true
                }
            }
            SettingRow {
                visible: !page.accessPage
                Layout.fillWidth: true
                title: "Брифинг при открытии"
                Switcher {
                    label: "Показ брифинга"
                    checked: !!page.prefs.briefing
                    onClicked: page.controller.save("briefing", !page.prefs.briefing)
                }
            }
            SettingRow {
                visible: !page.accessPage && !!page.prefs.briefing
                Layout.fillWidth: true
                title: "Частота"
                Choice {
                    model: page.frequencies
                    currentIndex: page.modes.indexOf(page.prefs.frequency)
                    onActivated: index => page.controller.save("frequency", page.modes[index])
                }
            }
            Disclosure {
                visible: !page.accessPage; Layout.fillWidth: true; title: "Параметры ожидания и доставки"
                SettingRow {
                    visible: !!page.prefs.briefing
                    Layout.fillWidth: true
                    title: "Ожидание при запуске, с"
                    DotNumber {
                        label: "Ожидание публикации в секундах"
                        from: 0
                        to: 15
                        value: page.prefs.wait_seconds ?? 3
                        onValueModified: page.controller.save("wait_seconds", value)
                    }
                }
                SettingRow {
                    visible: !page.accessPage; Layout.fillWidth: true
                    title: "Срок запроса брифинга, с"
                    DotNumber { label: "Срок запроса"; from: 30; to: 900; value: page.prefs.generation_timeout ?? 180
                        onValueModified: page.controller.save("generation_timeout", value) }
                }
                SettingRow {
                    visible: !page.accessPage; Layout.fillWidth: true
                    title: "Повторные попытки доставки"
                    DotNumber { label: "Повторные попытки"; from: 0; to: 2; value: page.prefs.generation_retries ?? 2
                        onValueModified: page.controller.save("generation_retries", value) }
                }
            }
            SectionTitle { visible: !page.accessPage; Layout.fillWidth: true; title: "Доставка брифинга"; glyph: "book-open" }
            StatusLabel {
                visible: !page.accessPage; Layout.fillWidth: true; glyph: panel.dot.briefing_subscription?.subscribed ? "check-circle" : "plug"
                label: Categories.subscriptionStates[panel.dot.briefing_subscription?.state] || "Нет сведений"
                ink: Theme.stateInk(panel.dot.briefing_subscription?.state)
            }
            Txt {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.pending_url; Layout.fillWidth: true
                text: Categories.approvalText(panel.dot.briefing_subscription); color: Theme.amber
            }
            Pair {
                visible: !page.accessPage && (!!panel.dot.briefing_subscription?.pending_url || !!panel.dot.briefing_subscription?.subscribed)
                Layout.fillWidth: true; label: "Получатель"
                value: panel.dot.briefing_subscription?.pending_url || panel.dot.briefing_subscription?.receiver_host || "—"
            }
            EventConnectionDetails { visible: !page.accessPage; Layout.fillWidth: true; lease: panel.dot.briefing_subscription }
            Pair { visible: !page.accessPage && !!panel.dot.generation?.state; Layout.fillWidth: true; label: "Последний запрос"; value: Theme.status(panel.dot.generation?.state) }
            Disclosure {
                visible: !page.accessPage && !!panel.dot.generation?.id; Layout.fillWidth: true
                title: "Ход последнего запроса брифинга"
                Repeater {
                    model: [["Запрос создан", "created"], ["Первая попытка отправки", "first_attempt_at"],
                            ["Webhook подтвердил доставку", "delivered_at"], ["Dot взял в работу", "started_at"],
                            ["Выпуск получен", "published_at"], ["Выпуск показан", "displayed_at"]]
                    Pair {
                        required property var modelData
                        Layout.fillWidth: true; label: modelData[0]
                        readonly property var stamp: panel.dot.generation?.[modelData[1]]
                        value: stamp ? Categories.stamp(typeof stamp === "string" ? Date.parse(stamp) : stamp*1000) : "Нет отметки"
                    }
                }
            }
            EventApprovalButton {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.pending_url
                text: "Разрешить получение запросов брифинга"; glyph: "shield-check"
                approvalAction: "approve_briefing"; lease: panel.dot.briefing_subscription
            }
            MarvinButton {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.approved
                text: "Отозвать подписку на брифинги"
                onClicked: panel.dotAction("forget_briefing", "", {})
            }
            MarvinButton {
                visible: !page.accessPage
                text: "Открыть брифинг"
                glyph: "book-open"
                onClicked: shell.openBriefing()
            }
        }
    }
}
