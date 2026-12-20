import QtQuick
import QtQuick.Layouts

Card {
    id: settings
    spacing: 12
    property bool recording: false
    Component.onCompleted: gameAssistant.refresh()
    Txt { text: "Игровой ассистент"; strong: true; size: 17 }
    SettingRow {
        Layout.fillWidth: true
        title: "Получатель по умолчанию"
        description: panel.preferences.gameAssistantRoute === "dot" ? "Кадр окна · итог одним сообщением" : "Кадр окна · потоковый ответ"
        Choice {
            model: ["Codex Sol", "Dot"]
            currentIndex: panel.preferences.gameAssistantRoute === "dot" ? 1 : 0
            onActivated: index => panel.preference("gameAssistantRoute", index ? "dot" : "codex")
        }
    }
    Repeater {
        model: ["codex", "dot"]
        RowLayout {
            required property string modelData
            readonly property var reason: gameAssistant.availability.error ?? gameAssistant.availability[modelData]
            Layout.fillWidth: true
            Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: parent.reason === "" ? Theme.green : Theme.amber }
            Txt { Layout.preferredWidth: 100; text: parent.modelData === "dot" ? "Dot" : "Codex Sol"; strong: true }
            Txt { Layout.fillWidth: true; text: parent.reason === "" ? "Доступен" : parent.reason ?? "Проверка…"; color: Theme.muted }
        }
    }
    SettingRow {
        Layout.fillWidth: true
        title: "Глобальная клавиша"
        description: settings.recording ? "Ctrl или Alt и основная клавиша. Esc отменяет запись." :
            gameAssistant.shortcutError || "Открывает строку над игрой. Повторное нажатие во время захвата отменяет запрос."
        MarvinButton {
            objectName: "gameAssistantShortcut"
            text: settings.recording ? "Нажмите сочетание…" : panel.preferences.gameAssistantKey
            onClicked: { forceActiveFocus(); settings.recording = !settings.recording }
            onActiveFocusChanged: if (!activeFocus) settings.recording = false
            Keys.priority: Keys.BeforeItem
            Keys.onPressed: event => {
                if (!settings.recording) return
                event.accepted = true
                if (event.isAutoRepeat || [Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta].includes(event.key)) return
                settings.recording = false
                if (event.key !== Qt.Key_Escape && (event.key !== Qt.Key_Tab || event.modifiers))
                    gameAssistant.record(event.key, event.modifiers)
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        text: "Enter или «Отправить» передаёт вопрос, один свежий кадр выбранного окна и доступные данные игры. Сменить окно и получателя можно в строке."
        color: Theme.muted
    }
    RowLayout {
        MarvinButton { text: "Открыть строку"; onClicked: gameAssistant.open(false) }
        MarvinButton { text: "Проверить доступ"; variant: "ghost"; onClicked: gameAssistant.refresh() }
    }
}
