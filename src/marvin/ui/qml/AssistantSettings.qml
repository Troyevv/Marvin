import QtQuick
import QtQuick.Layouts

Card {
    id: settings
    spacing: 12
    readonly property bool recording: panel.flightHotkeyCapturing
    Component.onCompleted: gameAssistant.refresh()
    onVisibleChanged: if (!visible) panel.cancelFlightHotkeyCapture()
    Component.onDestruction: panel.cancelFlightHotkeyCapture()
    Connections {
        target: panel
        function onFlightHotkeyCaptured(value) {
            if (settings.visible) panel.preference("gameAssistantKey", value)
        }
    }
    Connections {
        target: settings.Window.window
        function onActiveChanged() {
            if (!settings.Window.window.active) panel.cancelFlightHotkeyCapture()
        }
    }
    Txt { text: "Вызов игрового ассистента"; size: 17; strong: true }
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: "Горячая клавиша"; strong: true }
        Txt { objectName: "gameAssistantCurrent"; text: panel.preferences.gameAssistantKey; strong: true; color: Theme.blue }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        MarvinButton {
            objectName: "gameAssistantShortcut"
            text: settings.recording ? "Нажмите сочетание…" : "Изменить сочетание"
            variant: settings.recording ? "primary" : "normal"
            onClicked: {
                forceActiveFocus()
                panel.beginFlightHotkeyCapture(true)
            }
            onActiveFocusChanged: if (!activeFocus) panel.cancelFlightHotkeyCapture()
        }
        MarvinButton {
            objectName: "gameAssistantSingle"
            text: "Только F8"
            onClicked: {
                panel.cancelFlightHotkeyCapture()
                panel.preference("gameAssistantKey", "F8")
            }
        }
        MarvinButton {
            objectName: "gameAssistantReset"
            text: "Сбросить · Ctrl+Shift+F8"
            variant: "ghost"
            onClicked: {
                panel.cancelFlightHotkeyCapture()
                panel.preference("gameAssistantKey", "Ctrl+Shift+F8")
            }
        }
    }
    Txt {
        objectName: "gameAssistantShortcutInfo"
        Layout.fillWidth: true
        readonly property string problem: settings.recording ? panel.flightHotkeyError : gameAssistant.shortcutError
        text: problem || (settings.recording ? "Нажмите F1–F11, F13–F24 или сочетание с Ctrl или Alt. Esc отменяет запись." :
            "Игра может реагировать на Shift, Ctrl или Alt до вызова строки. Выберите свободную F-клавишу без модификаторов.")
        color: problem ? Theme.amber : Theme.muted
        size: 13
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    Txt { text: "Агент по умолчанию"; size: 17; strong: true }
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        Repeater {
            model: ["codex", "dot"]
            MarvinButton {
                required property string modelData
                objectName: "gameAssistantRoute-" + modelData
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                selected: panel.preferences.gameAssistantRoute === modelData
                Accessible.checked: selected
                Accessible.checkable: true
                text: modelData === "dot" ? "Dot" : "Codex Sol"
                variant: selected ? "primary" : "normal"
                glyph: selected ? "check" : "assistant-" + (modelData === "dot" ? "dot" : "sol")
                onClicked: panel.preference("gameAssistantRoute", modelData)
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        text: "Выбор в строке действует только для текущего разговора. Enter отправляет вопрос, один свежий кадр выбранного окна и сведения о доступных данных игры."
        color: Theme.muted
        size: 13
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
