import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property bool isolated: snapshot.state === "pr_testing"
    readonly property var requests: snapshot.requests || []
    property var cursors: []
    property var olderPage: null
    readonly property var last: requests[0] || ({})
    readonly property string nextCursor: olderPage ? olderPage.next : snapshot.requests_next || ""
    Connections {
        target: panel
        function onDotHistoryLoaded(before, data) {
            if (before === page.cursors[page.cursors.length-1]) page.olderPage = data;
        }
    }
    function previousPage() {
        cursors = cursors.slice(0, -1);
        if (cursors.length) panel.dotHistory(cursors[cursors.length-1]);
        else olderPage = null;
    }
    readonly property var names: ({
            pending: "Отправка",
            sent: "Ожидаем ответ",
            running: "Получатель работает над запросом",
            answered: "Ответ получен",
            failed: "Ошибка доставки",
            interrupted: "Прервано перезапуском",
            cancelled: "Запрос отменён",
            lease_expired: "Срок регистрации получателя истёк",
            revoked: "Запрос отменён после отзыва доступа",
            module_disabled: "Запрос остановлен вместе с Dot",
            recipient_changed: "Запрос завершён при смене получателя",
            expired: "Время ожидания истекло"
        })
    readonly property bool failure: ["failed", "interrupted", "expired", "revoked", "module_disabled", "recipient_changed","lease_expired"].includes(last.state)
    readonly property int stage: last.state === "answered" ? 3 : ["sent","running"].includes(last.state) ? 2 : last.state === "pending" ? 1 : 0
    readonly property int failedStage: last.state === "failed" ? 1 : last.state === "expired" ? 2 : -1
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        icon: "chat-text"
        kicker: "Запрос с устройства"
        title: page.isolated ? "Ручные запросы приостановлены" : page.names[page.last.state] || (page.snapshot.pending_url ? "Подтвердите получателя" : page.snapshot.subscribed ? "Можно отправить запрос" : "Подписка отсутствует")
        detail: page.isolated ? Categories.isolated + ". История доступна для просмотра." : page.failure ? (page.last.state === "expired" ? "В срок не пришёл коррелированный ответ. При необходимости отправьте новый запрос." : "Проверьте подписку и доступность получателя перед следующей отправкой.") : page.last.state === "running" ? "Получатель подтвердил начало работы над этим запросом." : page.last.state === "sent" ? "Получатель принял событие. Ответ появится в истории этого устройства." : page.last.state === "answered" ? "Ответ сохранён вместе с исходным вопросом." : page.snapshot.subscribed ? "Введите вопрос и отправьте его Dot." : "Подключите фонового получателя и подтвердите его адрес на этом устройстве."
        ink: page.isolated ? Theme.muted : page.failure ? Theme.danger : page.last.state === "answered" ? Theme.green : Theme.blue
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
                    text: page.isolated ? "Рабочий получатель изолирован" : page.snapshot.subscribed ? page.snapshot.receiver_host : "Нет активной подписки"
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: !!page.snapshot.pending_url
                Txt {
                    text: Categories.approvalText(page.snapshot)
                    strong: true
                    color: Theme.amber
                    Layout.fillWidth: true
                }
                Txt {
                    text: page.snapshot.pending_url || ""
                    Layout.fillWidth: true
                }
                EventApprovalButton {
                    buttonName: "approveManualReceiver"
                    text: "Разрешить этот адрес"
                    glyph: "shield-check"
                    approvalAction: "approve_callback"; lease: page.snapshot
                }
            }
            MarvinButton {
                visible: !!page.snapshot.approved || !!page.snapshot.pending_url
                text: "Отозвать согласие для запросов"
                onClicked: panel.dotAction("forget_callback", "", {})
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            StatusLabel {
                Layout.fillWidth: true; glyph: page.snapshot.subscribed ? "check-circle" : "plug"
                ink: Theme.stateInk(page.snapshot.state); label: Categories.subscriptionStates[page.snapshot.state] || "Новый запрос"
            }
            Entry {
                id: question
                enabled: !page.isolated
                objectName: "dotQuestion"
                text: page.controller.draft
                onTextEdited: page.controller.draft = text
                Layout.fillWidth: true
                maximumLength: 500
                Accessible.name: "Текст запроса"
                placeholderText: "Что передать получателю?"
            }
            MarvinButton {
                text: panel.dotSending ? "Передаём запрос…" : "Отправить запрос"
                glyph: "caret-right"
                variant: "primary"
                enabled: !!page.snapshot.subscribed && !!question.text.trim() && !panel.dotSending
                onClicked: panel.dotAction("request", question.text, {})
            }
            SettingRow {
                Layout.fillWidth: true
                title: "Показывать ответы поверх окон"
                description: "Ответы также сохраняются в истории. Можно перейти в другое приложение."
                Switcher {
                    objectName: "dotAutoShowAnswers"
                    label: "Автоматически показывать ответы Dot"
                    checked: page.snapshot.preferences?.auto_show_answers ?? true
                    onClicked: page.controller.save("auto_show_answers", !(page.snapshot.preferences?.auto_show_answers ?? true))
                }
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
                model: page.olderPage?.items || page.requests
                ColumnLayout {
                    id: thread
                    required property var modelData
                    readonly property bool bad: ["failed", "expired", "interrupted", "revoked", "module_disabled", "recipient_changed","lease_expired"].includes(modelData.state)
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
                        text: modelData.question || "Запрос к Dot"
                        strong: true
                        size: 18
                        Layout.fillWidth: true
                    }
                    Txt {
                        visible: !!text
                        text: modelData.answer || (modelData.has_rich ? "Структурированный ответ" : "")
                        Layout.fillWidth: true
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: "Ход доставки"
                        Repeater {
                            model: [["Создан","created"],["Первая попытка отправки","first_attempt_at"],["Webhook подтвердил доставку","delivered_at"],["Взят в работу","started_at"],["Ответ получен","answered_at"]]
                            Pair {
                                required property var modelData
                                Layout.fillWidth: true; label: modelData[0]
                                readonly property var stamp: thread.modelData[modelData[1]]
                                value: stamp == null ? "Нет отметки" : Categories.stamp(stamp*1000)
                            }
                        }
                        Repeater {
                            model: [["Обработка",thread.modelData.processing_seconds],["До ответа",thread.modelData.elapsed_seconds]].filter(v => v[1] != null)
                            Pair {
                                required property var modelData
                                Layout.fillWidth: true; label: modelData[0]; value: panel.formatNumber(Math.round(modelData[1]*10)/10,8) + " с"
                            }
                        }
                        Pair {
                            Layout.fillWidth: true; visible: thread.modelData.state === "answered"
                            label: "Показ ответа"
                            value: ({displayed:"Показ подтверждён", dismissed:"Окно закрыто после показа", stored:"Сохранён в истории",
                                     queued:"В очереди показа", expired:"Срок показа истёк"})[thread.modelData.presentation_receipt] || "Показ не подтверждён"
                        }
                        Pair { Layout.fillWidth: true; label: "Идентификатор"; value: thread.modelData.id }
                    }
                    MarvinButton {
                        visible: ["answered","failed","interrupted","expired","revoked","module_disabled","recipient_changed","lease_expired"].includes(thread.modelData.state) && !!thread.modelData.in_history
                        text: "Открыть в истории ответов"; variant: "link"; glyph: "book-open"
                        onClicked: panel.messageDetails("dot:" + thread.modelData.id)
                    }
                    MarvinButton {
                        visible: ["pending", "sent", "running"].includes(modelData.state)
                        text: "Отменить"
                        onClicked: panel.dotAction("cancel", modelData.id, {})
                    }
                }
            }
            RowLayout {
                visible: !!page.nextCursor || !!page.cursors.length
                MarvinButton { text: "Новее"; enabled: !!page.cursors.length; onClicked: page.previousPage() }
                MarvinButton {
                    text: "Ранее"; enabled: !!page.nextCursor
                    onClicked: {
                        if (page.cursors[page.cursors.length-1] !== page.nextCursor)
                            page.cursors = page.cursors.concat([page.nextCursor]);
                        panel.dotHistory(page.nextCursor);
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
                text: registration.expanded ? "Свернуть" : "Маршрут и клиент"
                variant: "link"; onClicked: registration.expanded = !registration.expanded
            }
        }
        Pair {
            Layout.fillWidth: true; visible: registration.expanded; label: "Обратное соединение"
            value: ({direct:"Напрямую", http:"HTTP-прокси", socks5:"SOCKS5-прокси"})[page.snapshot.callback_route] || "Маршрут неизвестен"
        }
        Pair { Layout.fillWidth: true; visible: registration.expanded && !!page.snapshot.tunnel_version; label: "Версия клиента"; value: page.snapshot.tunnel_version || "—" }
        EventConnectionDetails { Layout.fillWidth: true; lease: page.snapshot }
    }
}
