import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

GridLayout {
    id: wizard
    required property var bridge
    columns: bridge.compact ? 1 : 2
    columnSpacing: 18
    rowSpacing: 16
    property int step: 0
    property var draft: ({})
    property bool copied: false
    property bool alternative: false
    readonly property bool canRead: panel.grants.some(g => g.name === "read" && g.enabled)
    readonly property string pin: bridge.catalogue.offer_pin || ""
    function join(value, fingerprint) {
        bridge.request("server_pair_quick", {label: label.text.trim(), invite: value, pin: fingerprint})
        code.clear()
        link.clear()
    }

    function advance(operation, result) {
        if (operation === "server_pair_begin") {
            draft = result
            step = 1
            address.forceActiveFocus()
        } else {
            answer.clear()
            step = 2
            verified.forceActiveFocus()
        }
    }
    Card {
        visible: !bridge.compact
        Layout.fillWidth: true
        Layout.preferredWidth: 350
        Layout.alignment: Qt.AlignTop
        SectionTitle { Layout.fillWidth: true; title: "Marvin Server"; glyph: "stack" }
        Txt {
            Layout.fillWidth: true
            color: Theme.muted
            text: "После сверки Marvin проверит доступ к этому ПК через сервер. Если проверка пройдёт, сервер станет основным, а прямой туннель остановится. Действуют разрешения этого ПК."
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
        Repeater {
            model: !wizard.step && !bridge.paired
                ? ["На сервере выберите профиль или общий доступ и создайте приглашение.", "Вставьте ссылку или найдите сервер в домашней сети и введите код.", "Для автоматического входа после перезапуска сохраните чтение постоянно."]
                : ["Название и запрос", "Ответ сервера", "Сверка отпечатка"]
            delegate: Txt {
                required property int index
                required property string modelData
                Layout.fillWidth: true
                strong: index === wizard.step
                color: strong ? Theme.blue : Theme.muted
                text: (index < wizard.step ? "✓" : index + 1) + "　" + modelData
            }
        }
    }
    Card {
        Layout.fillWidth: true
        Layout.preferredWidth: 700
        Layout.alignment: Qt.AlignTop
        spacing: 14
        Txt { Layout.fillWidth: true; text: "Подключить Marvin Server"; size: 20; strong: true }
        ColumnLayout {
            Layout.fillWidth: true
            visible: wizard.step === 0
            spacing: 12
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                text: bridge.compact && !bridge.paired
                    ? "На сервере создайте приглашение для нужного профиля. Укажите имя этого ПК. После проверки сервер станет основным, прямой туннель остановится."
                    : "Как назвать этот компьютер в списке устройств?"
            }
            Entry {
                id: label
                objectName: "server-label"
                Layout.fillWidth: true
                Accessible.name: "Название компьютера"
                placeholderText: "Например, Рабочий ноутбук"
                maximumLength: 48
                enabled: !bridge.working
                onAccepted: if (bridge.paired) begin.clicked(); else link.forceActiveFocus()
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "read"
                visible: !bridge.paired
                enabled: !bridge.working
                description: "Для проверки связи разрешите чтение состояния и списка модулей. «Постоянно» сохранит доступ после перезапуска."
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: !bridge.paired
                spacing: 10
                Entry {
                    id: link
                    visible: !wizard.pin || !!link.text || wizard.alternative
                    objectName: "server-invite"
                    Layout.fillWidth: true
                    Accessible.name: "Ссылка со страницы владельца сервера"
                    placeholderText: "Вставьте ссылку из приглашения"
                    maximumLength: 512
                    echoMode: TextInput.Password
                    passwordMaskDelay: 0
                    enabled: !bridge.working
                    onAccepted: if (connectLink.enabled) connectLink.clicked()
                }
                MarvinButton {
                    id: connectLink
                    visible: link.visible
                    objectName: "server-join"
                    text: "Подключить по ссылке"
                    variant: "primary"
                    enabled: wizard.canRead && !bridge.working && !!label.text.trim() && !!link.text.trim()
                    onClicked: wizard.join(link.text.trim(), "")
                }
                MarvinButton {
                    objectName: "server-discover"
                    text: wizard.pin ? "Повторить поиск" : "Найти сервер для ввода кода"
                    enabled: !bridge.working && !!label.text.trim()
                    onClicked: {
                        wizard.alternative = false
                        wizard.join("", "")
                    }
                }
                MarvinButton {
                    text: "Вставить ссылку"
                    variant: "link"
                    visible: !!wizard.pin && !link.visible
                    enabled: !bridge.working
                    onClicked: { wizard.alternative = true; link.forceActiveFocus() }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: !!wizard.pin
                    text: "Сервер " + (bridge.catalogue.offer_host || "") + " · " + wizard.pin.slice(0, 16)
                         + "\nСверьте эти 16 символов со страницей владельца. Если они совпадают, введите код."
                }
                Entry {
                    id: code
                    objectName: "server-code"
                    Layout.fillWidth: true
                    visible: !!wizard.pin
                    enabled: !bridge.working
                    Accessible.name: "Одноразовый код"
                    placeholderText: "6 цифр из приглашения"
                    maximumLength: 6
                    validator: RegularExpressionValidator { regularExpression: /[0-9]{6}/ }
                    echoMode: TextInput.Password
                    passwordMaskDelay: 0
                    onAccepted: if (confirmCode.enabled) confirmCode.clicked()
                }
                MarvinButton {
                    id: confirmCode
                    objectName: "server-join-code"
                    text: "Совпадает, подключить"
                    visible: !!wizard.pin
                    enabled: wizard.canRead && !bridge.working && !!label.text.trim() && code.acceptableInput
                    variant: "primary"
                    onClicked: wizard.join(code.text, wizard.pin)
                }
                Txt {
                    Layout.fillWidth: true
                    visible: !!text
                    color: bridge.catalogue.joining ? Theme.muted : Theme.amber
                    text: bridge.catalogue.joining ? "Проверяем подключение…" : (bridge.catalogue.join_error || "")
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
            }
            MarvinButton {
                id: begin
                objectName: "server-begin"
                enabled: !bridge.working && !!label.text.trim()
                text: "Создать запрос для SSH"
                variant: "link"
                onClicked: bridge.request("server_pair_begin", {label: label.text.trim()})
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: wizard.step === 1
            spacing: 12
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                text: "В доверенной консоли установщика Marvin Server выберите подключение Desktop. Вставьте запрос, сверьте данные компьютера и подтвердите добавление."
            }
            Txt { Layout.fillWidth: true; strong: true; text: label.text.trim() }
            Txt { Layout.fillWidth: true; size: 14; color: Theme.muted; text: "ID компьютера · " + (wizard.draft.id || "") }
            Txt { Layout.fillWidth: true; size: 14; color: Theme.muted; text: "Ключ · " + (wizard.draft.fingerprint || "") }
            MarvinButton {
                glyph: wizard.copied ? "check" : "copy"
                text: wizard.copied ? "Запрос скопирован" : "Копировать запрос"
                onClicked: {
                    panel.copy(wizard.draft.request)
                    wizard.copied = true
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
            Txt { text: "Адрес сервера в частной сети"; size: 14; color: Theme.muted }
            Entry {
                id: address
                objectName: "server-address"
                Layout.fillWidth: true
                Accessible.name: "Частный IP-адрес сервера"
                placeholderText: "192.168.1.25"
                maximumLength: 64
            }
            Txt {
                Layout.fillWidth: true
                text: "Секретный ответ сервера · вставьте целиком, затем очистите буфер обмена"
                size: 14
                color: Theme.muted
            }
            RowLayout {
                Layout.fillWidth: true
                Entry {
                    id: answer
                    objectName: "server-answer"
                    Layout.fillWidth: true
                    implicitHeight: 50
                    echoMode: TextInput.Password
                    passwordMaskDelay: 0
                    maximumLength: 4096
                    Accessible.name: "Секретный ответ сервера"
                    placeholderText: "Вставьте ответ"
                }
                MarvinButton {
                    objectName: "server-paste"
                    text: "Вставить"
                    enabled: answer.canPaste
                    onClicked: { answer.selectAll(); answer.paste() }
                }
            }
            Txt {
                visible: answer.length > 0
                Layout.fillWidth: true
                color: Theme.muted
                size: 13
                text: "Символов в ответе · " + answer.length
            }
            MarvinButton {
                objectName: "server-inspect"
                variant: "primary"
                enabled: !bridge.busy && !!address.text.trim() && !!answer.text.trim()
                text: "Проверить отпечаток"
                onClicked: bridge.request("server_pair_inspect", {address: address.text.trim(), answer: answer.text.trim()})
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: wizard.step === 2
            spacing: 12
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                text: "Сверьте сервер независимо. Введите отпечаток SHA256, показанный отдельно в доверенной консоли сервера. Не берите его из переданного ответа."
            }
            Entry {
                id: verified
                objectName: "server-fingerprint"
                Layout.fillWidth: true
                Accessible.name: "Отпечаток хоста из доверенной консоли"
                placeholderText: "SHA256:…"
                maximumLength: 80
            }
            MarvinButton {
                objectName: "server-confirm"
                variant: "primary"
                text: "Сверить и перейти на сервер"
                enabled: !bridge.busy && !!verified.text.trim()
                onClicked: bridge.request("server_pair_confirm", {fingerprint: verified.text.trim()})
            }
        }
        RowLayout {
            MarvinButton {
                visible: wizard.step > 0
                text: "Назад"
                enabled: !bridge.busy
                onClicked: {
                    bridge.problem = ""
                    answer.clear()
                    verified.clear()
                    wizard.copied = false
                    wizard.step--
                }
            }
            MarvinButton {
                text: "Отмена"
                enabled: !bridge.working
                variant: "link"
                onClicked: bridge.wizard(false)
            }
        }
    }
}
