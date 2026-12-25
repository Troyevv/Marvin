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
            model: ["Название и запрос", "Ответ сервера", "Сверка отпечатка"]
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
                text: "Назовите этот компьютер, чтобы узнать его в списке устройств на сервере. Marvin подготовит открытый ключ автоматически."
            }
            Entry {
                id: label
                objectName: "server-label"
                Layout.fillWidth: true
                Accessible.name: "Название компьютера"
                placeholderText: "Например, Рабочий ноутбук"
                maximumLength: 48
                onAccepted: if (begin.enabled) begin.clicked()
            }
            MarvinButton {
                id: begin
                objectName: "server-begin"
                enabled: !bridge.busy && !!label.text.trim()
                text: "Создать запрос"
                variant: "primary"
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
                enabled: !bridge.busy
                variant: "link"
                onClicked: bridge.wizard(false)
            }
        }
    }
}
