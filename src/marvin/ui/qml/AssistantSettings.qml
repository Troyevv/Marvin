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
            gameAssistant.shortcutError || "Открывает строку над игрой. Повторите сочетание, чтобы отменить запрос, вернуть скрытый ответ или уточнить видимый."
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
        text: "Enter или «Отправить» передаёт вопрос, один свежий кадр выбранного окна и доступные данные игры. Нажмите на знак слева для выбора окна или на имя справа для смены получателя."
        color: Theme.muted
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    Txt { text: "Карточка ответа"; strong: true; size: 17 }
    SettingRow {
        Layout.fillWidth: true
        title: "Положение"
        Choice {
            objectName: "gameAssistantAnchor"
            model: ["Слева сверху","Сверху по центру","Справа сверху","Слева по центру","По центру",
                    "Справа по центру","Слева снизу","Снизу по центру","Справа снизу"]
            currentIndex: panel.preferences.gameAssistantAnchor
            onActivated: index => panel.preference("gameAssistantAnchor",index)
        }
    }
    Repeater {
        model: [["Масштаб","gameAssistantScale",75,150,5],["Непрозрачность фона","gameAssistantOpacity",45,100,1]]
        RowLayout {
            required property var modelData
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: modelData[0]; strong: true }
            RangeControl {
                objectName: modelData[1]
                Layout.preferredWidth: Math.min(196,settings.width*.32)
                from: modelData[2]; to: modelData[3]; stepSize: modelData[4]
                value: panel.preferences[modelData[1]]
                Accessible.name: modelData[0]
                onMoved: panel.preference(modelData[1], Math.round(value))
            }
            Txt { Layout.preferredWidth: 48; text: panel.preferences[modelData[1]] + " %" }
        }
    }
    SettingRow {
        Layout.fillWidth: true
        title: "Время показа"
        description: "Отсчёт начинается после полного ответа и приостанавливается при наведении."
        Choice {
            objectName: "gameAssistantSeconds"
            readonly property var seconds: [5,10,15,30,60,0]
            model: seconds.map(n => n ? n + " с" : "До закрытия")
            currentIndex: seconds.indexOf(panel.preferences.gameAssistantSeconds)
            onActivated: index => panel.preference("gameAssistantSeconds",seconds[index])
        }
    }
    RowLayout {
        MarvinButton { text: "Открыть строку"; onClicked: gameAssistant.open(false) }
        MarvinButton { text: "Проверить доступ"; variant: "ghost"; onClicked: gameAssistant.refresh() }
    }
}
