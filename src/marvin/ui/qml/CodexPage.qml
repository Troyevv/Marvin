import QtQuick
import QtQuick.Layouts

GridLayout {
    id: page
    objectName: "codexPage"
    columns: width >= 980 ? 2 : 1
    columnSpacing: 20; rowSpacing: 16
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
    property var tasks: []
    readonly property var latest: tasks[0] || ({})
    readonly property string focusId: taskId || snapshot.active || latest.id || ""
    readonly property var row: tasks.find(t => t.id === focusId) || ({})
    readonly property var detail: selected.task_id === focusId ? selected : ({})
    readonly property string resultState: detail.state || row.state || ""
    readonly property bool streaming: !!focusId && focusId === snapshot.active
    readonly property bool problem: ["failed", "interrupted", "needs_review", "expired"].includes(resultState)
    readonly property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    function tone(state) {
        if (state === "succeeded") return Theme.green
        if (state === "failed") return Theme.danger
        if (["interrupted", "needs_review", "expired"].includes(state)) return Theme.amber
        return state === "running" ? ink : Theme.muted
    }
    function icon(state) {
        return ({succeeded:"check-circle", failed:"warning", interrupted:"link-break", cancelled:"stop-circle",
                 running:"pulse", queued:"clock", expired:"timer"})[state] || "file-text"
    }
    function load() {
        panel.codexPage(before, modelOffset)
        if (focusId && (streaming || detail.state !== row.state || !detail.task_id)) panel.codexTask(focusId)
    }
    function openTask(id) {
        taskId = id
    }
    Component.onCompleted: load()
    onFocusIdChanged: if (focusId) panel.codexTask(focusId)
    Timer {
        interval: page.snapshot.active ? 450 : 1800
        running: page.visible && shell.visible
        repeat: true
        onTriggered: page.load()
    }
    Connections {
        target: panel
        function onCodexPageReady(value) {
            if ((value.before || 0) !== page.before || (value.model_offset || 0) !== page.modelOffset) return
            const rows = value.tasks || []
            if (JSON.stringify(page.tasks) !== JSON.stringify(rows)) page.tasks = rows
            page.snapshot = value
        }
        function onCodexTaskReady(value) { if (value.task_id === page.focusId) page.selected = value }
    }

    ColumnLayout {
        Layout.fillWidth: true; Layout.preferredWidth: page.columns === 2 ? 760 : 1
        Layout.alignment: Qt.AlignTop; spacing: 16
        CodexHero {
            objectName: "codexHero"
            Layout.fillWidth: true; snapshot: page.snapshot; moduleOn: page.enabledModule
            lastState: page.before === 0 ? page.latest.state || "" : ""
        }
        Card {
            id: response
            Layout.fillWidth: true; spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 10
                Glyph { symbol: page.focusId ? page.icon(page.resultState) : "chat-text"; color: page.focusId ? page.tone(page.resultState) : page.ink; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                Txt {
                    Layout.fillWidth: true; strong: true; size: 20
                    text: !page.focusId ? "Ответ Codex" : page.streaming ? "Прямой ответ" : page.problem ? "Диагностика задачи" : "Ответ задачи"
                }
                MarvinButton {
                    objectName: "codexCancel"
                    visible: page.streaming; text: "Отменить"; variant: "danger"; glyph: "stop-circle"
                    onClicked: panel.cancelJob(page.focusId)
                }
                MarvinButton {
                    visible: !!page.snapshot.active && !page.streaming; text: "К активной"; variant: "link"; onClicked: page.openTask(page.snapshot.active)
                }
            }
            Rectangle {
                id: output
                Layout.fillWidth: true
                implicitHeight: outputBody.implicitHeight + 32
                radius: 7; color: Theme.bg
                Rectangle {
                    anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
                    anchors.margins: 1; width: 3; radius: 1.5
                    color: page.focusId ? page.tone(page.resultState) : Theme.border
                    Behavior on color { ColorAnimation { duration: Theme.motion(output) } }
                }
                ColumnLayout {
                    id: outputBody
                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 17 }
                    spacing: 7
                    Txt {
                        Layout.fillWidth: true; strong: true; size: 14
                        color: page.focusId ? page.tone(page.resultState) : Theme.muted
                        text: page.streaming && page.snapshot.partial ? "Получено знаков · " + page.snapshot.partial.length : page.focusId ? Theme.status(page.resultState) : "Ответов пока нет"
                    }
                    Txt {
                        objectName: "codexOutput"
                        Layout.fillWidth: true; size: 16
                        text: !page.focusId ? "Ответ появится здесь, когда ChatGPT передаст задачу." :
                            page.streaming ? page.snapshot.partial || page.detail.partial || "Ожидание первой части ответа…" :
                            page.detail.result?.text || page.detail.diagnostic || Theme.error(page.row.error) || (page.resultState === "cancelled" ? "Выполнение остановлено." : "Получение результата…")
                    }
                    Txt {
                        visible: page.resultState === "interrupted"; Layout.fillWidth: true; color: Theme.amber; size: 14
                        text: "Итог на стороне Codex неизвестен. Marvin не отправлял задачу повторно."
                    }
                }
            }
            Txt {
                Layout.fillWidth: true; visible: !!page.focusId; color: Theme.muted; size: 13
                text: [page.row.session_id ? "Сессия " + page.row.session_id.slice(0,8) : "",
                       page.row.updated ? Theme.observationTime(page.row.updated) : ""].filter(Boolean).join("   ·   ")
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 6
            RowLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "История задач"; size: 20; strong: true }
                Glyph { symbol: "clock-counter-clockwise"; color: Theme.muted; Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
            }
            Txt {
                visible: !page.tasks.length; Layout.fillWidth: true; color: Theme.muted
                text: "В этом профиле ещё нет задач Codex."
            }
            Repeater {
                model: page.tasks
                MarvinButton {
                    required property var modelData
                    readonly property bool picked: page.focusId === modelData.id
                    Layout.fillWidth: true; implicitHeight: Math.max(50, contentItem.implicitHeight + 14)
                    objectName: "codexTask-" + modelData.id
                    Accessible.name: "Открыть задачу " + Theme.status(modelData.state) + ", сессия " + modelData.session_id.slice(0,8)
                    selected: picked; variant: "ghost"
                    onClicked: page.openTask(modelData.id)
                    contentItem: RowLayout {
                        spacing: 12
                        Glyph { symbol: page.icon(modelData.state); color: page.tone(modelData.state); Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Txt { Layout.fillWidth: true; text: Theme.status(modelData.state); strong: true; size: 15 }
                            Txt { Layout.fillWidth: true; text: "Сессия " + modelData.session_id.slice(0,8); color: Theme.muted; size: 13 }
                        }
                        Txt { text: Theme.observationTime(modelData.updated); color: Theme.muted; size: 13 }
                        Glyph { symbol: "caret-right"; color: picked ? page.ink : Theme.muted; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
                    }
                    background: Rectangle {
                        radius: 7
                        color: parent.hovered ? Theme.hover : parent.picked ? Theme.selected : Theme.surface
                        border.color: parent.visualFocus ? Theme.blue : parent.picked ? page.ink : Theme.border
                    }
                }
            }
            RowLayout {
                visible: page.before > 0 || !!page.snapshot.next
                MarvinButton { visible: page.before > 0; text: "Последние"; variant: "link"; onClicked: { page.taskId = ""; page.before = 0; page.load() } }
                MarvinButton { visible: !!page.snapshot.next; text: "Предыдущие задачи"; variant: "link"; onClicked: { page.taskId = ""; page.before = page.snapshot.next; page.load() } }
            }
        }
    }

    ColumnLayout {
        Layout.fillWidth: true; Layout.preferredWidth: page.columns === 2 ? 420 : 1
        Layout.alignment: Qt.AlignTop; spacing: 16
        Card {
            Layout.fillWidth: true
            RowLayout {
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: "Подключение"; strong: true; size: 19 }
                MarvinButton {
                    objectName: "codexRefresh"; text: "Проверить"; glyph: "arrows-clockwise"; enabled: page.enabledModule
                    onClicked: panel.refreshCodex()
                }
            }
            Pair { Layout.fillWidth: true; label: "App Server"; value: page.snapshot.version || "Нет сведений" }
            Pair { Layout.fillWidth: true; label: "Последняя проверка"; value: Theme.observationTime(page.snapshot.observed_at) }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt { text: "Квота подписки"; strong: true; size: 16 }
            Repeater {
                model: Object.entries(page.snapshot.limits || {})
                ColumnLayout {
                    required property var modelData
                    readonly property var used: modelData[1].usedPercent
                    Layout.fillWidth: true; spacing: 5
                    Pair { Layout.fillWidth: true; label: modelData[0] === "primary" ? "Основное окно" : "Дополнительное окно"; value: used == null ? "Неизвестно" : used + "% использовано" }
                    Bar { visible: used != null; Layout.fillWidth: true; value: used ?? 0; ink: used >= 100 ? Theme.danger : page.ink }
                    Txt { visible: !!modelData[1].resetsAt; Layout.fillWidth: true; color: Theme.muted; size: 13; text: "Сброс " + Theme.observationTime(modelData[1].resetsAt * 1000) }
                }
            }
            Txt { Layout.fillWidth: true; visible: !Object.keys(page.snapshot.limits || {}).length; text: "Данных о лимитах нет"; color: Theme.muted; size: 14 }
        }
        Card {
            Layout.fillWidth: true
            Txt { text: "Параметры анализа"; strong: true; size: 19 }
            SettingRow {
                Layout.fillWidth: true; title: "Модель"; description: page.chosen.id || ""
                Choice {
                    objectName: "codexModel"; Accessible.name: "Модель Codex"
                    model: page.names; enabled: page.enabledModule && page.catalog.length > 0
                    currentIndex: Math.max(0, page.names.indexOf(page.chosenModel))
                    onActivated: i => panel.chooseCodex(i ? page.names[i] : "", "")
                }
            }
            RowLayout {
                visible: page.modelOffset > 0 || !!page.snapshot.more_models
                MarvinButton { visible: page.modelOffset > 0; text: "Назад"; variant: "link"; onClicked: { page.modelOffset -= 16; page.load() } }
                MarvinButton { visible: !!page.snapshot.more_models; text: "Ещё модели"; variant: "link"; onClicked: { page.modelOffset += 16; page.load() } }
            }
            SettingRow {
                Layout.fillWidth: true; title: "Уровень рассуждения"
                Choice {
                    objectName: "codexEffort"; Accessible.name: "Уровень рассуждения"
                    model: page.levels; enabled: page.enabledModule && page.levels.length > 1
                    currentIndex: Math.max(0, page.levels.indexOf(page.snapshot.selection?.effort || ""))
                    onActivated: i => panel.chooseCodex(page.chosenModel, i ? page.levels[i] : "")
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
            Txt { text: "Разрешения"; strong: true; size: 16 }
            GrantRow { Layout.fillWidth: true; grantName: "codex" }
            GrantRow { Layout.fillWidth: true; grantName: "image"; description: "Для передачи каждого PNG потребуется локальное согласие." }
            Pair { Layout.fillWidth: true; label: "Анализ одного кадра"; value: page.snapshot.vision?.ready ? "Доступен" : page.snapshot.vision?.reason === "codex_model" ? "Нужна модель с поддержкой изображений" : "Недоступен" }
        }
    }
}
