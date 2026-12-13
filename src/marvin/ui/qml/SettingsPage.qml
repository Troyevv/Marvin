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

    }
    MarvinButton {
        objectName: "openOnboarding"
        text: panel.state.onboarding?.mode === "paused" ? "Продолжить настройку" : "Первоначальная настройка"
        glyph: "plug"
        onClicked: shell.go("onboarding")
    }
    Tabs {
        Layout.fillWidth: true
        compact: settings.width < 820
        labels: ["Подключение", "Доступ", "Окно ответов", "Данные", "Приложение", "Персонализация"]
        icons: ["plug", "shield-check", "desktop", "database", "gear-six","monitor"]
        Layout.bottomMargin: settings.width > 820 ? 22 : 28
        selected: shell.settingsTab
        onPick: index => shell.settingsTab = index
    }
    Loader {
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [connection, access, appearance, storage, application, personalisation][shell.settingsTab]
    }
    Component { id: personalisation; Personalisation {} }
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
        ServerConnection {}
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
                Layout.preferredWidth: 737
                Layout.alignment: Qt.AlignTop
                spacing: 18
                Txt {
                    text: "Внешний вид окна ответов"
                    strong: true
                    size: 17
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Монитор"
                    description: panel.overlayGeometry.missingScreen
                        ? "Дисплей отключён. Используется основной" : panel.overlayGeometry.screen || ""
                    Choice {
                        objectName: "overlay-monitor"
                        readonly property var ids: [""].concat(panel.screens, ["@active"],
                            panel.overlayGeometry.missingScreen ? [panel.preferences.screen] : [])
                        model: ids.map(id => id === "" ? "Основной" : id === "@active" ? "Активное приложение" : id)
                        currentIndex: Math.max(0, ids.indexOf(ids.includes(panel.preferences.screen) ? panel.preferences.screen : panel.overlayGeometry.selectedScreen))
                        onActivated: index => panel.preference("screen", ids[index])
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Ширина окна"
                    description: panel.preferences.widthMode === "adaptive" ? "Отчёт расширяется для таблиц и графиков" : "Одинаковая для любого ответа"
                    Choice {
                        objectName: "overlay-widthMode"
                        model: ["Фиксированная", "По содержимому"]
                        currentIndex: panel.preferences.widthMode === "adaptive" ? 1 : 0
                        onActivated: index => panel.preference("widthMode", index ? "adaptive" : "fixed")
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: "Высота окна"
                    description: panel.preferences.heightMode === "fixed" ? "Одинаковая для любого ответа" : "По длине ответа до заданного предела"
                    Choice {
                        objectName: "overlay-heightMode"
                        model: ["Автоматическая", "Фиксированная"]
                        currentIndex: panel.preferences.heightMode === "fixed" ? 1 : 0
                        onActivated: index => panel.preference("heightMode", index ? "fixed" : "auto")
                    }
                }
                component RangeSetting: ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Pair {
                        Layout.fillWidth: true
                        label: modelData[1]
                        value: Math.round(slider.value) + modelData[4]
                    }
                    RangeControl {
                        id: slider
                        objectName: "overlay-" + modelData[0]
                        Accessible.name: modelData[1]
                        Layout.fillWidth: true
                        from: modelData[2]
                        to: modelData[3]
                        value: panel.preferences[modelData[0]]
                        stepSize: 1
                        onMoved: panel.setNumber(modelData[0], Math.round(value))
                    }
                }
                Repeater {
                    model: [["font","Размер текста",15,24," px"],["duration","Время показа",3,120," с"]]
                    RangeSetting {}
                }
                Disclosure {
                    objectName: "overlayDetails"; Layout.fillWidth: true; title: "Точные размеры и оформление"
                    Repeater {
                        model: [
                            ["width", panel.preferences.widthMode === "adaptive" ? "Ширина простого ответа" : "Ширина карточки",320,800," px"],
                            ["maxHeightPercent", panel.preferences.heightMode === "fixed" ? "Высота окна" : "Максимальная высота",20,90,"%"],
                            ["opacity","Непрозрачность",60,100,"%"],["offset","Отступ от края",0,100," px"]
                        ]
                        RangeSetting {}
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    visible: !!panel.preferences.animations
                    title: "Постепенное появление текста"
                    Switcher {
                        objectName: "overlay-typingEnabled"
                        label: "Постепенное появление текста"
                        checked: panel.preferences.typingEnabled
                        onClicked: panel.preference("typingEnabled", checked)
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: panel.preferences.typingEnabled && panel.preferences.animations
                    Pair { Layout.fillWidth: true; label: "Скорость печати"; value: panel.preferences.typingSpeed + " зн./с" }
                    RangeControl {
                        objectName: "overlay-typingSpeed"
                        Accessible.name: "Скорость печати"
                        Layout.fillWidth: true; from: 20; to: 240; stepSize: 1
                        value: panel.preferences.typingSpeed
                        onMoved: panel.setNumber("typingSpeed", Math.round(value))
                    }
                }
                MarvinButton {
                    objectName: "resetOverlay"
                    text: "Восстановить по умолчанию"
                    glyph: "arrows-clockwise"
                    onClicked: panel.resetOverlay()
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 16
                Card {
                    Layout.fillWidth: true
                    Txt {
                        text: "Предпросмотр"
                        size: 17
                        strong: true
                    }
                    Rectangle {
                        id: stage
                        property bool longExample: false
                        property bool dismissed: false
                        Layout.fillWidth: true
                        implicitHeight: Math.max(175, (preview.height + 2*preview.margin) * preview.scale + 18)
                        color: "#111317"
                        radius: 9
                        clip: true
                        AnswerCard {
                            id: preview
                            objectName: "inlineAnswerPreview"
                            readonly property real margin: panel.overlayGeometry.margin ?? panel.preferences.offset
                            readonly property real fit: Math.min(1, (stage.width - 16) / Math.max(490,width+2*margin))
                            visible: !stage.dismissed
                            width: panel.widthForAnswer(message, panel.preferences.widthMode, panel.preferences.width, panel.preferences.font, panel.overlayGeometry.availableWidth || panel.preferences.width)
                            height: boundedHeight(panel.overlayGeometry.maxHeight || 510)
                            scale: fit
                            transformOrigin: Item.TopLeft
                            x: 8 + margin * fit + Math.max(0,stage.width-16-(width+2*margin)*fit) * (panel.preferences.anchor % 3)/2
                            y: 6 + margin * fit + Math.max(0,stage.height - 12 - (height + 2*margin)*fit) * Math.floor(panel.preferences.anchor / 3)/2
                            opacity: panel.preferences.opacity / 100
                            message: stage.longExample ? panel.longPreviewContent : panel.previewContent
                            onPinRequested: pinned = !pinned
                            onCloseRequested: reason => {
                                if (reason === "history") shell.go("history")
                                else stage.dismissed = true
                            }
                        }
                        MarvinButton {
                            visible: stage.dismissed
                            anchors.centerIn: parent
                            text: "Открыть предпросмотр"
                            onClicked: stage.dismissed = false
                        }
                    }
                    Pair { Layout.fillWidth: true; label: "Ответы и уведомления"; value: picker.selectedLabel }
                    PositionPicker {
                        id: picker
                        Layout.fillWidth: true
                        popupWidth: shell.liveAnswerSize.width || preview.width
                        popupHeight: shell.liveAnswerSize.height || preview.height
                    }
                    MarvinButton {
                        objectName: "previewOverlay"
                        text: "Показать окно ответов"
                        glyph: "monitor"
                        onClicked: stage.longExample ? panel.previewLongAnswer() : panel.previewAnswer()
                    }
                    MarvinButton {
                        objectName: "previewNotification"
                        text: "Показать уведомление"
                        glyph: "monitor"
                        enabled: !panel.preferences.dnd
                        hint: panel.preferences.dnd ? "Включён режим «Не беспокоить»" : ""
                        onClicked: panel.previewNotification()
                    }
                    MarvinButton {
                        Layout.fillWidth: true
                        text: stage.longExample ? "Короткий пример" : "Пример длинного ответа"
                        glyph: "file-text"
                        objectName: "toggleLongPreview"
                        onClicked: { stage.longExample = !stage.longExample; stage.dismissed = false; panel.updateOpenPreview(stage.longExample) }
                    }
                }
                Card {
                    Layout.fillWidth: true
                    SettingRow {
                        Layout.fillWidth: true
                        title: "Не беспокоить"
                        description: "Обычные ответы остаются в очереди"
                        Switcher {
                            objectName: "overlay-dnd"
                            label: "Не беспокоить"
                            checked: panel.preferences.dnd
                            onClicked: panel.preference("dnd", checked)
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: "Анимации интерфейса"
                        Switcher {
                            objectName: "overlay-animations"
                            label: "Анимации интерфейса"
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
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: 737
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
                    value: "История сборов System"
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
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 16
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 15
                    Txt {
                        text: "Локальные данные"
                        strong: true
                        size: 17
                    }
                    Txt {
                        readonly property var stores: panel.state.storage || []
                        text: stores.length ? (stores.reduce((total, item) => total + item.bytes, 0) / 1048576).toFixed(
                                                  2) + " МБ" : "—"
                        size: 29
                        strong: true
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: "Занято по хранилищам"
                        Repeater {
                            model: panel.state.storage || []
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Pair {
                                    Layout.fillWidth: true
                                    label: modelData.label || modelData.name + ".sqlite"
                                    value: (modelData.bytes / 1048576).toFixed(2) + " МБ"
                                }
                                Bar {
                                    Layout.fillWidth: true
                                    value: 100 * modelData.bytes / Math.max(1, (panel.state.storage || []).reduce((n, s) => n
                                                                                                                            + s.bytes,
                                    0))
                                }
                            }
                        }
                    }
                }
                Card {
                    Layout.fillWidth: true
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
    }
    Component {
        id: application
        GridLayout {
            columns: settings.width < 780 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            UpdateCard {
                Layout.fillWidth: true
                Layout.columnSpan: parent.columns
                visible: !!panel.state.updates?.enabled
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 737
                Layout.alignment: Qt.AlignTop
                spacing: 18
                MarvinButton {
                    visible: !!panel.state.updates?.enabled
                    objectName: "openPrTesting"
                    text: "Приёмка pull request…"
                    glyph: "arrow-square-out"
                    onClicked: panel.openPrTesting()
                }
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
                        description: panel.state.updates?.enabled ? "Для текущего пользователя Windows" : "Доступно в установленном Marvin"
                        Switcher {
                            label: "Автозапуск"
                            enabled: !!panel.state.updates?.enabled
                            checked: !!panel.state.updates?.autostart
                            onClicked: panel.updateAction("autostart", checked ? "on" : "off")
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        visible: !!panel.state.updates?.enabled
                        title: "Запрашивать права администратора"
                        description: "Со следующего запуска, включая вход в Windows. Каждый раз потребуется согласие UAC. При отказе Marvin запустится с обычными правами."
                        Switcher {
                            label: "Запрашивать права администратора"
                            checked: !!panel.state.updates?.admin
                            onClicked: panel.updateAction("admin", checked ? "on" : "off")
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
                        title: "Анимации интерфейса"
                        description: "Переходы, индикаторы и окно ответов"
                        Switcher {
                            label: "Анимации интерфейса"
                            checked: panel.preferences.animations
                            onClicked: panel.preference("animations", checked)
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: "Масштаб интерфейса"
                        Choice {
                            model: ["85%", "100%", "110%", "125%", "150%"]
                            currentIndex: [85, 100, 110, 125, 150].indexOf(panel.preferences.scale)
                            onActivated: index => panel.setNumber("scale", [85, 100, 110, 125, 150][index])
                        }
                    }
                    MarvinButton {
                        objectName: "quitRuntime"
                        text: "Завершить приложение"
                        glyph: "power"
                        onClicked: panel.quitRuntime()
                    }
                }
                Card {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.minimumHeight: 237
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
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 18
                Card {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 447
                    Layout.alignment: Qt.AlignTop
                    Txt {
                        text: "О Marvin"
                        strong: true
                        size: 17
                    }
                    Txt {
                        text: "Версия " + marvinVersion
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                    MarvinButton {
                        text: "Репозиторий проекта"
                        variant: "link"
                        onClicked: panel.link("https://github.com/Troyevv/Marvin")
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: "Технические сведения"; expanded: !!panel.state.helper?.retry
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
                            text: panel.state.helper?.state === "optional" ? "Установить компонент" : "Повторить подготовку"
                            onClicked: panel.retryHelper()
                        }
                    }
                }
                Card {
                    Layout.fillWidth: true
                    Layout.minimumHeight: 180
                    SectionTitle {
                        Layout.fillWidth: true
                        glyph: "database"
                        title: "Локальный профиль"
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: "Хранение"
                        value: "На этом компьютере"
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: "Активные модули"
                        value: shell.activeModules + " / " + shell.modules.length
                    }
                }
            }
        }
    }
}
