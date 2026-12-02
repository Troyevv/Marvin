import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Dialogs

ColumnLayout {
    id: settings
    spacing: 20
    Heading {
        Layout.fillWidth: true
        title: "Настройки"
        subtitle: "Подключение, разрешения, окно ответов и хранение данных."
        Badge {
            visible: settings.width > 620
            text: "Локальный профиль"
            ink: Theme.green
        }
    }
    Tabs {
        Layout.fillWidth: true
        labels: ["Подключение", "Доступ", "Окно ответов", "Данные", "Приложение"]
        icons: ["plug", "shield-check", "desktop", "database", "gear-six"]
        selected: shell.settingsTab
        onPick: index => shell.settingsTab = index
    }
    Loader {
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [connection, access, appearance, storage, application][shell.settingsTab]
    }
    FileDialog {
        id: reportDialog
        title: "Диагностический отчёт"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "json"
        nameFilters: ["JSON (*.json)"]
        onAccepted: panel.exportDiagnostics(selectedFile.toString())
    }
    Component {
        id: connection
        ConnectionPage {}
    }
    Component {
        id: access
        AccessPage {}
    }
    Component {
        id: appearance
        GridLayout {
            columns: settings.width < 790 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            Card {
                Layout.fillWidth: true
                Layout.preferredWidth: 620
                spacing: 18
                Txt {
                    text: "Положение и оформление"
                    strong: true
                    size: 17
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Монитор"
                    description: "Левый верхний угол рабочей области"
                    Choice {
                        model: ["Основной"].concat(panel.screens)
                        currentIndex: Math.max(0, model.indexOf(panel.preferences.screen))
                        onActivated: index => panel.preference("screen", index ? model[index] : "")
                    }
                }
                Repeater {
                    model: [["width", "Ширина", 320, 800, " px"], ["offset", "Отступ", 0, 100, " px"], ["font",
                                                                                                        "Размер текста",
                                                                                                        15, 24, " px"],
                        ["opacity", "Непрозрачность", 60, 100, "%"], ["duration", "Время показа", 3, 120, " с"]]
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Pair {
                            Layout.fillWidth: true
                            label: modelData[1]
                            value: Math.round(slider.value) + modelData[4]
                        }
                        Slider {
                            id: slider
                            Accessible.name: modelData[1]
                            Layout.fillWidth: true
                            from: modelData[2]
                            to: modelData[3]
                            value: panel.preferences[modelData[0]]
                            stepSize: 1
                            onPressedChanged: if (!pressed)
                                                  panel.preference(modelData[0], Math.round(value))
                            onMoved: if (!pressed)
                                         panel.preference(modelData[0], Math.round(value))
                        }
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 360
                Layout.alignment: Qt.AlignTop
                spacing: 16
                Card {
                    Layout.fillWidth: true
                    Txt {
                        text: "Предпросмотр"
                        size: 17
                        strong: true
                    }
                    Card {
                        Layout.fillWidth: true
                        color: "#212631"
                        spacing: 12
                        Txt {
                            text: "marvin   ·   Ответ"
                            strong: true
                            color: Theme.blue
                        }
                        Txt {
                            text: "Окно ответов"
                            strong: true
                            size: panel.preferences.font + 1
                        }
                        Txt {
                            text: "Карточка появится на выбранном мониторе."
                            color: Theme.muted
                            size: panel.preferences.font
                            Layout.fillWidth: true
                        }
                    }
                    MarvinButton {
                        text: "Показать окно ответов"
                        glyph: "monitor"
                        onClicked: panel.previewAnswer()
                    }
                }
                Card {
                    Layout.fillWidth: true
                    SettingRow {
                        Layout.fillWidth: true
                        title: "Не беспокоить"
                        description: "Обычные ответы остаются в очереди"
                        Switcher {
                            label: "Не беспокоить"
                            checked: panel.preferences.dnd
                            onClicked: panel.preference("dnd", checked)
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: "Плавное появление"
                        Switcher {
                            label: "Плавное появление"
                            checked: panel.preferences.animations
                            onClicked: panel.preference("animations", checked)
                        }
                    }
                }
            }
        }
    }
    Component {
        id: storage
        GridLayout {
            columns: settings.width < 760 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 18
                Txt {
                    text: "История и сроки хранения"
                    strong: true
                    size: 17
                }
                Repeater {
                    model: [["messages", "Ответы Marvin"], ["audit", "Журнал аудита"]]
                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        title: modelData[1]
                        Choice {
                            model: [7, 14, 30, 90, 180, 365].map(v => v + " дн.")
                            currentIndex: [7, 14, 30, 90, 180, 365].indexOf(panel.state.retention?.[modelData[0]] ?? (
                                                                                modelData[0] === "audit" ? 180 : 30))
                            onActivated: index => panel.keepDays(modelData[0], [7, 14, 30, 90, 180, 365][index])
                        }
                    }
                }
                Pair {
                    Layout.fillWidth: true
                    label: "Диагностические снимки"
                    value: "Хранилище · R3"
                }
                Pair {
                    Layout.fillWidth: true
                    label: "Игровые журналы"
                    value: "Без автоудаления"
                }
                Notice {
                    Layout.fillWidth: true
                    message: "Активные задачи, ожидающие ответы, планы и материалы отката сохраняются."
                }
            }
            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 15
                Txt {
                    text: "Локальные данные"
                    strong: true
                    size: 17
                }
                Repeater {
                    model: panel.state.storage || []
                    Pair {
                        required property var modelData
                        Layout.fillWidth: true
                        label: modelData.name + ".sqlite"
                        value: (modelData.bytes / 1048576).toFixed(2) + " МБ"
                    }
                }
                Txt {
                    text: "Диагностический отчёт"
                    strong: true
                    size: 17
                }
                Txt {
                    text: "Состояние модулей, маршрут и версии компонентов."
                    Layout.fillWidth: true
                    color: Theme.muted
                }
                MarvinButton {
                    text: "Скачать JSON"
                    glyph: "download-simple"
                    onClicked: reportDialog.open()
                }
                MarvinButton {
                    text: "Резервная копия"
                    glyph: "database"
                    enabled: !panel.action
                    onClicked: {
                        panel.startJob("backup");
                        shell.go("tasks");
                    }
                }
                MarvinButton {
                    text: "Проверить хранилища"
                    glyph: "check-circle"
                    enabled: !panel.action
                    onClicked: {
                        panel.startJob("verify_storage");
                        shell.go("tasks");
                    }
                }
            }
        }
    }
    Component {
        id: application
        GridLayout {
            columns: settings.width < 780 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 20
                Txt {
                    text: "Запуск и поведение"
                    strong: true
                    size: 17
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Запускать вместе с Windows"
                    description: "Будет доступно с Marvin.exe в R4.3"
                    Switcher {
                        label: "Автозапуск"
                        enabled: false
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Запускать свёрнутым"
                    description: "При следующем запуске с системным треем"
                    Switcher {
                        checked: panel.preferences.startHidden
                        label: "Запускать свёрнутым"
                        onClicked: panel.preference("startHidden", checked)
                    }
                }
                Pair {
                    Layout.fillWidth: true
                    label: "Закрытие окна"
                    value: "Скрывать в трей"
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Масштаб интерфейса"
                    Choice {
                        model: ["85%", "100%", "110%", "125%", "150%"]
                        currentIndex: [85, 100, 110, 125, 150].indexOf(panel.preferences.scale)
                        onActivated: index => panel.preference("scale", [85, 100, 110, 125, 150][index])
                    }
                }
                MarvinButton {
                    text: "Завершить Marvin"
                    glyph: "power"
                    onClicked: panel.quitRuntime()
                }
            }
            Card {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                Txt {
                    text: "Экстренная остановка"
                    size: 17
                    strong: true
                }
                Txt {
                    text: "Отключает удалённый доступ локально."
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                Choice {
                    model: ["Ctrl+Alt+Pause", "Ctrl+Alt+F12"]
                    currentIndex: model.indexOf(panel.preferences.hotkey)
                    onActivated: index => panel.preference("hotkey", model[index])
                }
                Txt {
                    visible: !!panel.keyError
                    text: panel.keyError
                    color: Theme.amber
                    Layout.fillWidth: true
                }
                Txt {
                    text: "О Marvin"
                    strong: true
                    size: 17
                }
                MarvinButton {
                    text: "Репозиторий проекта"
                    variant: "link"
                    onClicked: panel.link("https://github.com/Troyevv/Marvin")
                }
                MarvinButton {
                    text: "Техническое задание"
                    variant: "link"
                    onClicked: panel.link("https://github.com/Troyevv/Marvin/blob/main/docs/SPEC_V1.md")
                }
                Txt {
                    text: "Нативный исполнитель"
                    strong: true
                    size: 16
                }
                Txt {
                    text: panel.state.helper?.message || "Ожидание runtime"
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                MarvinButton {
                    visible: panel.state.helper?.retry || false
                    text: "Повторить подготовку"
                    onClicked: panel.retryHelper()
                }
            }
        }
    }
}
