import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    objectName: "codexPage"
    spacing: 16
    property var snapshot: ({})
    property var selected: ({})
    property int before: 0
    property int modelOffset: 0
    property string taskId: ""
    readonly property var catalog: snapshot.models || []
    readonly property var names: ["Автовыбор"].concat(catalog.map(m => m.id))
    readonly property string chosenModel: snapshot.selection?.model || ""
    readonly property var chosen: catalog.find(m => chosenModel ? m.id === chosenModel : m.default) || ({})
    readonly property var levels: ["По умолчанию"].concat(chosen.efforts || [])
    readonly property bool enabledModule: shell.modules.some(m => m.name === "codex" && m.state === "running")
    function load() {
        panel.codexPage(before, modelOffset)
        if (taskId) panel.codexTask(taskId)
    }
    Component.onCompleted: load()
    Timer {
        interval: page.snapshot.active ? 450 : 1800
        running: page.visible && shell.visible
        repeat: true
        onTriggered: page.load()
    }
    Connections {
        target: panel
        function onCodexPageReady(value) { if ((value.before || 0) === page.before && (value.model_offset || 0) === page.modelOffset) page.snapshot = value }
        function onCodexTaskReady(value) { if (value.task_id === page.taskId) page.selected = value }
    }
    Card {
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: "Подключение к OpenAI"; strong: true; size: 18 }
            MarvinButton {
                text: "Проверить"; glyph: "arrows-clockwise"; enabled: page.enabledModule
                onClicked: panel.refreshCodex()
            }
        }
        Notice {
            Layout.fillWidth: true
            warning: !page.snapshot.ready
            message: page.snapshot.ready ? "App Server готов принимать задачи." : page.snapshot.diagnostic || "Получение состояния…"
        }
        GridLayout {
            Layout.fillWidth: true
            columns: page.width > 660 ? 3 : 1
            uniformCellWidths: true
            Fact { Layout.fillWidth: true; label: "Версия App Server"; glyph: "circuitry"; value: page.snapshot.version || "Нет сведений" }
            Fact { Layout.fillWidth: true; label: "Авторизация"; glyph: "key"; value: page.snapshot.auth === "chatgpt" ? "ChatGPT · " + (page.snapshot.plan || "план неизвестен") : page.snapshot.auth === "signed_out" ? "Требуется вход" : page.snapshot.auth || "Нет сведений" }
            Fact { Layout.fillWidth: true; label: "Проверено"; glyph: "clock"; value: page.snapshot.observed_at ? Theme.stamp(page.snapshot.observed_at) : "Нет сведений" }
        }
        Txt { text: "Лимиты подписки"; strong: true; Layout.fillWidth: true }
        Repeater {
            model: Object.entries(page.snapshot.limits || {})
            Txt {
                required property var modelData
                Layout.fillWidth: true
                text: (modelData[0] === "primary" ? "Основное окно" : "Дополнительное окно") + "  ·  использовано " +
                    modelData[1].usedPercent + "%" + (modelData[1].resetsAt ? "  ·  сброс " + new Date(modelData[1].resetsAt * 1000).toLocaleString() : "")
            }
        }
        Txt { visible: !Object.keys(page.snapshot.limits || {}).length; text: "Данных о лимитах нет"; color: Theme.muted }
    }
    Card {
        Layout.fillWidth: true
        Txt { text: "Параметры задач"; strong: true; size: 18 }
        SettingRow {
            Layout.fillWidth: true; title: "Модель"; description: "Каталог текущего App Server"
            Choice {
                objectName: "codexModel"
                model: page.names; enabled: page.enabledModule && page.catalog.length > 0
                currentIndex: Math.max(0, page.names.indexOf(page.chosenModel))
                onActivated: i => panel.chooseCodex(i ? page.names[i] : "", "")
            }
        }
        RowLayout {
            visible: page.modelOffset > 0 || !!page.snapshot.more_models
            MarvinButton { visible: page.modelOffset > 0; text: "Предыдущие модели"; variant: "link"; onClicked: { page.modelOffset -= 16; page.load() } }
            MarvinButton { visible: !!page.snapshot.more_models; text: "Ещё модели"; variant: "link"; onClicked: { page.modelOffset += 16; page.load() } }
        }
        SettingRow {
            Layout.fillWidth: true; title: "Уровень reasoning"; description: page.chosen.id || ""
            Choice {
                model: page.levels; enabled: page.enabledModule && page.levels.length > 1
                currentIndex: Math.max(0, page.levels.indexOf(page.snapshot.selection?.effort || ""))
                onActivated: i => panel.chooseCodex(page.chosenModel, i ? page.levels[i] : "")
            }
        }
        Pair { Layout.fillWidth: true; label: "Анализ одного кадра"; value: page.snapshot.vision?.ready ? "Доступен" : page.snapshot.vision?.reason === "codex_model" ? "Выберите модель с поддержкой изображений" : "Недоступен" }
        GrantRow { Layout.fillWidth: true; grantName: "codex" }
        GrantRow { Layout.fillWidth: true; grantName: "image"; description: "Передача каждого PNG требует отдельного локального решения." }
    }
    Card {
        Layout.fillWidth: true
        Txt { text: "Задачи и сессии"; strong: true; size: 18 }
        EmptyState { Layout.fillWidth: true; visible: !page.snapshot.tasks?.length; glyph: "stack"; title: "Задач Codex пока нет"; detail: "Здесь появятся задачи, запрошенные через ChatGPT." }
        Repeater {
            model: page.snapshot.tasks || []
            RowLayout {
                required property var modelData
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; text: "Сессия " + modelData.session_id.slice(0, 8); strong: true }
                    Txt { Layout.fillWidth: true; text: Theme.stamp(modelData.updated) + "  ·  " + Theme.status(modelData.state); color: Theme.muted; size: 13 }
                }
                MarvinButton { visible: page.snapshot.active === modelData.id; text: "Отменить"; variant: "danger"; onClicked: panel.cancelJob(modelData.id) }
                MarvinButton { text: "Результат"; variant: "ghost"; onClicked: { page.taskId = modelData.id; panel.codexTask(page.taskId) } }
            }
        }
        RowLayout {
            visible: page.before > 0 || !!page.snapshot.next
            MarvinButton { visible: page.before > 0; text: "Последние"; variant: "link"; onClicked: { page.before = 0; page.load() } }
            MarvinButton { visible: !!page.snapshot.next; text: "Предыдущие задачи"; variant: "link"; onClicked: { page.before = page.snapshot.next; page.load() } }
        }
        Txt {
            visible: !!page.taskId || !!page.snapshot.active
            text: page.taskId ? (page.selected.result?.text || page.selected.partial || page.selected.diagnostic || Theme.status(page.selected.state)) : page.snapshot.partial || "Ожидание ответа Codex…"
            Layout.fillWidth: true
        }
    }
}
