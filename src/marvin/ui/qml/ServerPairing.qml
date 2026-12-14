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
            text: qsTranslate("ServerPairing", "The server can access permitted tools on this PC only after switching modes. Changes require local approval.")
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
        Repeater {
            model: [qsTranslate("ServerPairing", "Name and request"), qsTranslate("ServerPairing", "Server response"), qsTranslate("ServerPairing", "Verify fingerprint")]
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
        Txt { Layout.fillWidth: true; text: qsTranslate("ServerPairing", "Connect Marvin Server"); size: 20; strong: true }
        ColumnLayout {
            Layout.fillWidth: true
            visible: wizard.step === 0
            spacing: 12
            Txt {
                Layout.fillWidth: true
                color: Theme.muted
                text: qsTranslate("ServerPairing", "Name this PC to identify it in the server device list. Marvin will generate a public key.")
            }
            Entry {
                id: label
                objectName: "server-label"
                Layout.fillWidth: true
                Accessible.name: qsTranslate("ServerPairing", "Computer name")
                placeholderText: qsTranslate("ServerPairing", "For example, Work laptop")
                maximumLength: 48
                onAccepted: if (begin.enabled) begin.clicked()
            }
            MarvinButton {
                id: begin
                objectName: "server-begin"
                enabled: !bridge.busy && !!label.text.trim()
                text: qsTranslate("ServerPairing", "Create request")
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
                text: qsTranslate("ServerPairing", "In the trusted Marvin Server installer console, choose Desktop pairing. Paste the request, verify computer details and confirm adding it.")
            }
            Txt { Layout.fillWidth: true; strong: true; text: label.text.trim() }
            Txt { Layout.fillWidth: true; size: 14; color: Theme.muted; text: qsTranslate("ServerPairing", "Computer ID · ") + (wizard.draft.id || "") }
            Txt { Layout.fillWidth: true; size: 14; color: Theme.muted; text: qsTranslate("ServerPairing", "Key · ") + (wizard.draft.fingerprint || "") }
            MarvinButton {
                glyph: wizard.copied ? "check" : "copy"
                text: wizard.copied ? qsTranslate("ServerPairing", "Request copied") : qsTranslate("ServerPairing", "Copy request")
                onClicked: {
                    panel.copy(wizard.draft.request)
                    wizard.copied = true
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
            Txt { text: qsTranslate("ServerPairing", "Private network server address"); size: 14; color: Theme.muted }
            Entry {
                id: address
                objectName: "server-address"
                Layout.fillWidth: true
                Accessible.name: qsTranslate("ServerPairing", "Private server IP address")
                placeholderText: "192.168.1.25"
                maximumLength: 64
            }
            Txt {
                Layout.fillWidth: true
                text: qsTranslate("ServerPairing", "Secret server response · paste in full, then clear clipboard")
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
                    Accessible.name: qsTranslate("ServerPairing", "Secret server response")
                    placeholderText: qsTranslate("ServerPairing", "Paste response")
                }
                MarvinButton {
                    objectName: "server-paste"
                    text: qsTranslate("ServerPairing", "Paste")
                    enabled: answer.canPaste
                    onClicked: { answer.selectAll(); answer.paste() }
                }
            }
            Txt {
                visible: answer.length > 0
                Layout.fillWidth: true
                color: Theme.muted
                size: 13
                text: qsTranslate("ServerPairing", "Response characters · ") + answer.length
            }
            MarvinButton {
                objectName: "server-inspect"
                variant: "primary"
                enabled: !bridge.busy && !!address.text.trim() && !!answer.text.trim()
                text: qsTranslate("ServerPairing", "Check fingerprint")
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
                text: qsTranslate("ServerPairing", "Verify the server independently. Enter the SHA256 fingerprint shown separately in the trusted server console. Never use a fingerprint from the response.")
            }
            Entry {
                id: verified
                objectName: "server-fingerprint"
                Layout.fillWidth: true
                Accessible.name: qsTranslate("ServerPairing", "Host fingerprint from trusted console")
                placeholderText: "SHA256:…"
                maximumLength: 80
            }
            MarvinButton {
                objectName: "server-confirm"
                variant: "primary"
                text: qsTranslate("ServerPairing", "Verify and connect")
                enabled: !bridge.busy && !!verified.text.trim()
                onClicked: bridge.request("server_pair_confirm", {fingerprint: verified.text.trim()})
            }
        }
        RowLayout {
            MarvinButton {
                visible: wizard.step > 0
                text: qsTranslate("ServerPairing", "Back")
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
                text: qsTranslate("ServerPairing", "Cancel")
                enabled: !bridge.busy
                variant: "link"
                onClicked: bridge.wizard(false)
            }
        }
    }
}
