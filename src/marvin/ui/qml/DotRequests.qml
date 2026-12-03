import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property var requests: snapshot.requests || []
    readonly property var last: requests[0] || ({})
    readonly property var names: ({
            pending: "Отправка",
            sent: "Ожидаем ответ",
            running: "Получатель работает над запросом",
            answered: "Ответ получен",
            failed: "Ошибка доставки",
            interrupted: "Прервано перезапуском",
            cancelled: "Запрос отменён",
            expired: "Время ожидания истекло"
        })
    readonly property bool failure: ["failed", "interrupted", "expired"].includes(last.state)
    readonly property int stage: last.state === "answered" ? 3 : ["sent","running"].includes(last.state) ? 2 : last.state === "pending" ? 1 : 0
    readonly property int failedStage: last.state === "failed" ? 1 : last.state === "expired" ? 2 : -1
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        icon: "chat-text"
        kicker: "Запрос с устройства"
        title: page.names[page.last.state] || (page.snapshot.pending_url ? "Подтвердите получателя" : page.snapshot.subscribed ? "Можно отправить запрос" : "Подписка отсутствует")
        detail: page.failure ? (page.last.state === "expired" ? "В срок не пришёл коррелированный ответ. При необходимости отправьте новый запрос." : "Проверьте подписку и доступность получателя перед следующей отправкой.") : page.last.state === "running" ? "Получатель подтвердил начало работы над этим запросом." : page.last.state === "sent" ? "Получатель принял событие. Ответ появится в истории этого устройства." : page.last.state === "answered" ? "Ответ сохранён вместе с исходным вопросом." : page.snapshot.subscribed ? "Подтверждённый адрес · " + page.snapshot.receiver_host : "Для доставки нужна подписка MCP Events и локальное подтверждение адреса."
        ink: page.failure ? Theme.danger : page.last.state === "answered" ? Theme.green : Theme.blue
        DotSync {
            visible: page.controller.wide
            phase: page.last.state || "idle"
            Layout.preferredWidth: 94
            Layout.preferredHeight: 72
        }
        ColumnLayout {
            spacing: 8
            RowLayout {
                spacing: 4
                Repeater {
                    model: ["chat-text", "plugs-connected", "check-circle"]
                    RowLayout {
                        required property int index
                        required property string modelData
                        spacing: 4
                        Rectangle {
                            visible: index > 0
                            implicitWidth: 18
                            implicitHeight: 1
                            color: index < page.stage ? Theme.blue : Theme.border
                        }
                        Rectangle {
                            id: stepNode
                            implicitWidth: 34
                            implicitHeight: 34
                            radius: 17
                            color: index < page.stage ? Theme.selected : Theme.surface
                            border.color: index === page.failedStage ? Theme.danger : index < page.stage ? Theme.blue : Theme.border
                            SequentialAnimation on opacity {
                                running: ["pending", "sent", "running"].includes(page.last.state) && index === page.stage && Theme.motion(page, true) > 0
                                loops: Animation.Infinite
                                NumberAnimation {
                                    from: .45
                                    to: 1
                                    duration: 650
                                }
                                NumberAnimation {
                                    from: 1
                                    to: .45
                                    duration: 650
                                }
                                onRunningChanged: if (!running)
                                    stepNode.opacity = 1
                            }
                            Glyph {
                                anchors.centerIn: parent
                                symbol: index === page.failedStage ? "warning" : modelData
                                color: index === page.failedStage ? Theme.danger : index < page.stage ? Theme.blue : Theme.muted
                                width: 17
                                height: 17
                            }
                        }
                    }
                }
            }
            Txt {
                text: "Запрос  →  Доставка  →  Ответ"
                color: Theme.muted
                size: 13
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 550
            Layout.alignment: Qt.AlignTop
            Txt {
                text: "Получатель"
                strong: true
                size: 20
            }
            RowLayout {
                Glyph {
                    symbol: page.snapshot.subscribed ? "link" : "link-break"
                    color: page.snapshot.subscribed ? Theme.blue : Theme.muted
                }
                Txt {
                    Layout.fillWidth: true
                    text: page.snapshot.subscribed ? page.snapshot.receiver_host : "Нет активной подписки"
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: !!page.snapshot.pending_url
                Txt {
                    text: "Подтвердите адрес для исходящего HTTPS"
                    strong: true
                    color: Theme.amber
                    Layout.fillWidth: true
                }
                Txt {
                    text: page.snapshot.pending_url || ""
                    Layout.fillWidth: true
                }
                MarvinButton {
                    text: "Разрешить этот адрес"
                    glyph: "shield-check"
                    onClicked: panel.dotAction("approve_callback", page.snapshot.pending_url, {})
                }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            Txt {
                text: "Новый запрос"
                strong: true
                size: 18
            }
            Entry {
                id: question
                objectName: "dotQuestion"
                text: page.controller.draft
                onTextEdited: page.controller.draft = text
                Layout.fillWidth: true
                maximumLength: 500
                Accessible.name: "Текст запроса"
                placeholderText: "Что передать получателю?"
            }
            MarvinButton {
                text: "Отправить запрос"
                glyph: "caret-right"
                variant: "primary"
                enabled: !!page.snapshot.subscribed && !!question.text.trim()
                onClicked: panel.dotAction("request", question.text, {})
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 780
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "clock-counter-clockwise"
                    color: Theme.blue
                }
                Txt {
                    text: "История запросов"
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                visible: !page.requests.length
                text: "Отправленных запросов пока нет."
                color: Theme.muted
                Layout.fillWidth: true
            }
            Repeater {
                model: page.requests
                ColumnLayout {
                    id: thread
                    required property var modelData
                    readonly property bool bad: ["failed", "expired", "interrupted"].includes(modelData.state)
                    readonly property color ink: bad ? Theme.danger : modelData.state === "answered" ? Theme.green : Theme.blue
                    Layout.fillWidth: true
                    spacing: 8
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Glyph {
                            symbol: thread.bad ? "warning" : thread.modelData.state === "answered" ? "check-circle" : "clock"
                            color: thread.ink
                        }
                        Txt {
                            text: page.names[thread.modelData.state] || "Статус неизвестен"
                            strong: true
                            color: thread.ink
                            Layout.fillWidth: true
                        }
                    }
                    Txt {
                        text: modelData.question || modelData.id
                        strong: true
                        size: 18
                        Layout.fillWidth: true
                    }
                    Txt {
                        visible: !!text
                        text: modelData.answer || ""
                        Layout.fillWidth: true
                    }
                    Txt {
                        text: "ID · " + modelData.id
                        color: Theme.muted
                        size: 13
                        Layout.fillWidth: true
                    }
                    MarvinButton {
                        visible: ["pending", "sent", "running"].includes(modelData.state)
                        text: "Отменить"
                        onClicked: panel.dotAction("cancel", modelData.id, {})
                    }
                }
            }
        }
    }
    Card {
        Layout.fillWidth: true
        property bool expanded: false
        id: registration
        RowLayout {
            Layout.fillWidth: true
            Glyph { symbol: "plugs-connected"; color: Theme.blue }
            Txt { text: "Регистрация подписки"; size: 20; strong: true; Layout.fillWidth: true }
            MarvinButton {
                text: registration.expanded ? "Свернуть" : "Все этапы"
                variant: "link"; onClicked: registration.expanded = !registration.expanded
            }
        }
        Txt {
            Layout.fillWidth: true
            text: "Обратный HTTPS · " + ({direct:"напрямую", http:"HTTP-прокси", socks5:"SOCKS5-прокси"}[page.snapshot.callback_route] || "маршрут неизвестен") + (page.snapshot.tunnel_version ? "   ·   tunnel-client " + page.snapshot.tunnel_version : "")
            color: Theme.muted
        }
        Txt {
            visible: !page.snapshot.registration?.length
            Layout.fillWidth: true
            text: "В этом сеансе Marvin ещё не зарегистрировал входящих вызовов MCP Events."
        }
        Repeater {
            model: (page.snapshot.registration || []).slice(0, registration.expanded ? 32 : 4)
            RowLayout {
                required property var modelData
                Layout.fillWidth: true
                Txt { text: Qt.formatTime(new Date(modelData.at), "HH:mm:ss"); color: Theme.muted; size: 14 }
                Txt {
                    Layout.fillWidth: true
                    text: (Categories.registration[modelData.stage] || modelData.stage) + (modelData.detail ? " · " + modelData.detail : "")
                    color: /error|rejected|invalid|timeout/.test(modelData.stage) ? Theme.amber : Theme.text
                }
            }
        }
    }
}
