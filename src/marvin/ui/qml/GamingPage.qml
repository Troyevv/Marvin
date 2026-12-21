import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

ColumnLayout {
    id: page
    readonly property alias navigation: tabs
    objectName: "gamingPage"
    spacing: 11
    readonly property bool narrow: width < 530
    readonly property var mod: shell.modules.find(m => m.name === "gaming") || ({})
    readonly property bool running: mod.state === "running" && !mod.paused
    readonly property bool allowed: running && panel.grants.some(g => g.name === "gaming_read" && g.enabled)
    property bool assistantOpen: false
    readonly property bool shown: !assistantOpen && visible && Window.window?.visible && Window.window.visibility !== Window.Minimized
    property int tab: 0
    property var catalog: []
    readonly property var liveGames: catalog.filter(g => g.running)
    property string catalogRevision: ""
    property int currentPage: 0
    property int record: -1
    property string gameId: ""
    property string sourceId: ""
    property string viewId: ""
    property string pinned: ""
    property string ticket: ""
    property string action: ""
    property string notice: ""
    property bool warning: false
    property var dataSet: ({})
    property var filterBy: null
    property bool editing: false
    property bool confirming: false
    property string expandedStream: ""
    property string removingStream: ""
    property bool addingStream: false
    readonly property var game: dataSet.game || ({})
    readonly property var source: dataSet.source || ({})
    readonly property var job: dataSet.import || ({})
    readonly property var view: dataSet.view || ({})
    readonly property var stats: dataSet.sections?.[0]
    readonly property var focusSection: dataSet.sections?.[1]
    readonly property bool connected: !!source.source_id
    readonly property bool activeJob: source.state === "indexing"
    readonly property bool supported: game.profile_state === "available"
    readonly property bool hasData: !!dataSet.ref
    readonly property bool stale: hasData && (dataSet.freshness !== "latest_known" || dataSet.ref.snapshot_id !== dataSet.latest_snapshot?.snapshot_id)
    readonly property var budgets: [
        ["compressed","Входной файл",256,64,512,"МиБ"],
        ["expanded","Распакованный поток",1536,256,3072,"МиБ"],
        ["memory","Память исполнителя",256,128,512,"МиБ"],
        ["timeout","Время разбора",60,15,180,"с"]
    ]
    readonly property var messages: ({
        incomplete: "Запись не завершена", waiting_for_save: "Ожидание сохранения",
        unsupported_format: "Формат сохранения не поддерживается",
        invalid_gzip: "Файл GZIP повреждён или имеет другой формат",
        invalid_zip: "Архив ZIP повреждён или имеет неподдерживаемую структуру",
        binary_tokens: "Бинарный режим не поддерживается. Выберите текстовое сохранение",
        missing_fields: "В сохранении нет обязательных данных для снимка",
        invalid_xml: "Некорректная структура XML",
        queued: "В очереди на импорт", stabilizing: "Проверка завершения записи",
        copying: "Чтение сохранения", decoding: "Разбор сохранения", publishing: "Сохранение снимка",
        unsupported_version: "Версия контейнера сохранения не поддерживается",
        resource_limit: "Достигнут предел обработки",
        budget_invalid: "Восстановите бюджет обработки", cancelled: "Импорт отменён",
        source_unavailable: "Источник недоступен", permission_denied: "Доступ отозван",
        queue_full: "Очередь задач заполнена", paused: "Автообновление приостановлено",
        ready: "Снимок готов", error: "Ошибка импорта", waiting: "Ожидание снимка",
        unavailable: "Источник недоступен", indexing: "Разбор сохранения"
    })
    function showValue(v) {
        if (v === null || v === undefined) return "Не указано"
        if (typeof v === "boolean") return v ? "Да" : "Нет"
        return typeof v === "number" ? v.toLocaleString(Qt.locale("ru_RU"), "f", 0) : String(v)
    }
    function gameStatus(g) {
        const state = g.running ? "Запущена" : g.installed ? "Установлена" :
                      g.detected ? "Найден каталог" : "Не обнаружена"
        return state + (g.profile_state === "available" ? " · Есть профиль" : " · Без профиля")
    }
    function chooseFolder(installation) {
        if (!allowed || !supported || picker.visible) return
        picker.installation = installation
        picker.gameId = gameId
        const suggestion = installation ? "" : dataSet.folders?.[0] || dataSet.folder || ""
        picker.currentFolder = panel.gamingFolderUrl(suggestion)
        notice = ""
        picker.open()
    }
    function issue(verb, extra) {
        if (!allowed || (ticket && action !== "read")) return
        if (verb !== "read") notice = ""
        action = verb
        const args = Object.assign({game_id:gameId, source_id:sourceId}, extra || {})
        ticket = panel.gamingRequest(verb, args)
    }
    function refresh() {
        if (!shown || !allowed) return
        issue("read", {catalog_revision:catalogRevision, tab:tab, view_id:viewId, page:currentPage, search:search.text,
                       snapshot_id:tab === 1 ? pinned : "", condition:filterBy})
    }
    function resetRows() {
        record = -1
        currentPage = 0
        pinned = ""
        filterBy = null
        search.clear()
    }
    function selectGame(key, sid) {
        if (ticket && action !== "read") return
        gameId = key
        sourceId = sid || ""
        dataSet = {}
        viewId = ""
        editing = confirming = false
        notice = ""
        resetRows()
        refresh()
    }
    function switchTab(index) {
        if (index === 1 && tab !== 1) {
            pinned = ""
            currentPage = 0
        }
        tab = index
        record = -1
        confirming = false
        notice = ""
        refresh()
    }
    function saveLimits() {
        const limits = {}
        for (let i=0; i<budgets.length; ++i) {
            const input = inputs.itemAt(i).input
            if (!input.acceptableInput) {
                notice = "Проверьте пределы поля «" + budgets[i][1] + "»."
                warning = true
                input.forceActiveFocus()
                return
            }
            limits[budgets[i][0]] = Number(input.text)
        }
        issue("budget", {budget:limits})
    }
    onAllowedChanged: {
        if (!allowed) {
            picker.close()
            gameSearch.clear()
            catalog = []
            catalogRevision = ""
            dataSet = {}
            ticket = ""
            notice = ""
            sourceId = pinned = ""
        } else Qt.callLater(refresh)
    }
    onShownChanged: if (shown) Qt.callLater(refresh)
    Component.onCompleted: Qt.callLater(refresh)
    Timer {
        running: page.shown && page.allowed && !page.ticket
        interval: page.activeJob ? 550 : 3000
        repeat: true
        onTriggered: page.refresh()
    }
    Timer { id: typing; interval: 220; onTriggered: page.refresh() }
    Connections {
        target: panel
        function onGamingResult(id, result) {
            if (id !== page.ticket || !page.allowed) return
            page.ticket = ""
            if (result.error) {
                page.notice = result.error
                page.warning = true
                if (page.action === "read") {
                    page.dataSet = {}
                    page.pinned = ""
                    page.currentPage = 0
                }
                return
            }
            if (page.action === "read") {
                if (page.dataSet.ref && result.ref?.snapshot_id !== page.dataSet.ref.snapshot_id) page.notice = ""
                if (result.items) {
                    page.catalog = result.items
                    page.catalogRevision = result.catalog_revision || ""
                    delete result.items
                }
                if (JSON.stringify(page.dataSet) !== JSON.stringify(result))
                    page.dataSet = result
                page.gameId = result.game?.game_id || ""
                page.sourceId = result.source?.source_id || ""
                if (page.tab === 1 && result.ref) {
                    page.pinned = result.ref.snapshot_id
                    page.viewId = result.view.view_id
                }
                return
            }
            if (page.action === "connect") {
                page.addingStream = false
                page.expandedStream = result.source_id
            }
            if (page.action === "disconnect") page.removingStream = page.expandedStream = ""
            page.warning = false
            page.notice = ({x4_install:"Мод установлен. Запустите X4 и загрузите копию сохранения.", x4_rollback:"Предыдущий комплект восстановлен.",
                x4_remove:"Мод удалён. Сохранения не изменены.", x4_focus:"Выбор обновлён. Ожидаем новый снимок.",connect:"Подключение добавлено.", disconnect:"Доступ отозван.", budget: "Бюджет сохранён для следующего импорта.", allow:"Чтение сохранений разрешено.",
                revoke:"Доступ отозван.", cancel:"Запрошена отмена.", install:"Установка проверена."})[page.action]
                || ({unchanged:"Изменений файлов нет", waiting_for_save:"Ожидание сохранения",
                     queued:"Импорт в очереди", already_running:"Задание выполняется", deferred:"Обработка отложена"})[result.disposition] || ""
            if (page.action === "allow" || page.action === "revoke") {
                page.sourceId = result.source_id || ""
                page.dataSet = {}
                page.resetRows()
                page.confirming = page.editing = false
            }
            page.refresh()
        }
    }
    component Note: Txt { Layout.fillWidth: true; size: 12; color: Theme.muted }
    component Title: Txt { Layout.fillWidth: true; size: 15; strong: true }
    component Box: Card { Layout.fillWidth: true; pad: 13; radius: 9; spacing: 8; border.width: 0 }
    component Action: MarvinButton { typeSize: 13; implicitHeight: 34; enabled: !page.ticket || page.action === "read" }
    component Rule: Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    RowLayout {
        Layout.fillWidth: true
        Action { text: "Модули"; glyph:"caret-left"; variant:"link"; onClicked: shell.go("modules","") }
        Note { text: "/    Gaming" }
        Action {
            visible: !page.running
            text: page.mod.paused ? "Продолжить" : "Включить модуль"
            selected: true
            onClicked: page.mod.paused ? panel.pauseModule("gaming", true) : panel.module("gaming", true)
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.narrow ? 1 : 2
        RowLayout {
            Tile { glyph: page.mod.icon || "gaming"; implicitWidth: 34; implicitHeight: 34 }
            Title { text: "Marvin Gaming"; size: page.narrow ? 20 : 25 }
        }
        MarvinButton {
            objectName: "openAssistantSettings"
            Layout.alignment: Qt.AlignRight
            text: page.assistantOpen ? "К играм" : "Игровой ассистент"
            glyph: page.assistantOpen ? "caret-left" : "gear-six"
            onClicked: {
                page.assistantOpen = !page.assistantOpen
                shell.briefingScroll.contentY = 0
            }
        }
    }
    Loader {
        Layout.fillWidth: true
        active: page.assistantOpen
        visible: active
        sourceComponent: Component { AssistantSettings {} }
    }
    Note {
        visible: !page.assistantOpen && page.liveGames.length > 0
        text: "Запущено " + page.liveGames.length + " · " + page.liveGames.slice(0,5).map(g=>g.title).join(", ")
    }
    Box {
        visible: !page.assistantOpen && !page.allowed
        Title { text: page.running ? "Разрешение Gaming" : "Gaming выключен" }
        Note { text: "Разрешите чтение через MCP. Каталоги сохранений и удалённая сверка подключаются отдельно." }
        GrantRow { Layout.fillWidth: true; grantName: "gaming_read"; visible: page.running }
    }
    Tabs {
        id: tabs
        objectName: "gamingTabs"
        visible: !page.assistantOpen && page.allowed
        Layout.fillWidth: true
        labels: ["Обзор","Данные","Источники"]
        selected: page.tab
        tabHeight: 36
        onPick: index => page.switchTab(index)
        Keys.onLeftPressed: page.switchTab((page.tab+2)%3)
        Keys.onRightPressed: page.switchTab((page.tab+1)%3)
        Keys.onPressed: event => {
            if (event.key === Qt.Key_Home || event.key === Qt.Key_End) {
                page.switchTab(event.key === Qt.Key_Home ? 0 : 2)
                event.accepted = true
            }
        }
    }
    Note { visible: !page.assistantOpen && !!page.dataSet.invalid_profiles; color: Theme.amber
        text: "Не удалось загрузить профили (" + (page.dataSet.invalid_profiles || 0) + "). Проверьте версию и формат." }
    GridLayout {
        visible: !page.assistantOpen && page.allowed
        Layout.fillWidth: true
        columns: page.narrow ? 1 : 2
        columnSpacing: 12
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Title { text: "Каталог игр"; size: 17 }
            Note {
                objectName: "gamingCatalogStatus"
                text: !page.catalogRevision ? "Получаем список игр…" :
                      "Поддерживается " + page.catalog.filter(g=>g.profile_state === "available").length +
                      "  ·  Обнаружено " + page.catalog.filter(g=>g.detected).length +
                      "  ·  Установлено " + page.catalog.filter(g=>g.installed).length
            }
        }
        Entry {
            id: gameSearch
            objectName: "gamingCatalogSearch"
            Layout.fillWidth: true; Layout.minimumWidth: 0
            Layout.maximumWidth: page.narrow ? Infinity : 320
            placeholderText: "Поиск по названию или коду игры"
            Accessible.name: placeholderText
            maximumLength: 128
            leftPadding: 35; rightPadding: 34
            Glyph { symbol:"magnifying-glass"; x:10; anchors.verticalCenter:parent.verticalCenter; width:17; height:17 }
            Action {
                anchors.right: parent.right; anchors.rightMargin: 5; anchors.verticalCenter: parent.verticalCenter
                visible: !!gameSearch.text; variant: "link"; glyph: "x"; hint: "Очистить поиск"
                onClicked: { gameSearch.clear(); gameSearch.forceActiveFocus() }
            }
            onTextChanged: gameGrid.positionViewAtBeginning()
            Keys.onEscapePressed: clear()
            onAccepted: if (gameGrid.count) page.selectGame(gameGrid.model[0].game_id)
            Keys.onDownPressed: if (gameGrid.count) { gameGrid.currentIndex = 0; gameGrid.forceActiveFocus() }
        }
    }
    Note { visible: !page.assistantOpen && page.allowed && !!page.catalogRevision && !gameGrid.count
        text: gameSearch.text ? "Ничего не найдено. Измените запрос." : "Нет игр для отображения" }
    GridView {
        id: gameGrid
        objectName: "gamingCatalog"
        visible: !page.assistantOpen && page.allowed && count > 0
        Layout.fillWidth: true; Layout.minimumWidth: 0
        readonly property int columns: Math.max(1, Math.floor((width - 12) / 244))
        cellWidth: Math.floor((width - 12) / columns)
        cellHeight: 76
        Layout.preferredHeight: Math.min(page.narrow ? 2 : 3, Math.ceil(count / columns)) * cellHeight
        clip: true
        reuseItems: true
        boundsBehavior: Flickable.StopAtBounds
        keyNavigationEnabled: true
        activeFocusOnTab: true
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        model: {
            const query = gameSearch.text.trim().toLowerCase()
            return query ? page.catalog.filter(g => (g.title+" "+g.game_id).toLowerCase().includes(query)) : page.catalog
        }
        Keys.onReturnPressed: if (currentItem) page.selectGame(currentItem.modelData.game_id)
        Keys.onSpacePressed: if (currentItem) page.selectGame(currentItem.modelData.game_id)
        delegate: Button {
            id: gameButton
            required property var modelData
            required property int index
            objectName: "gamingGame-" + modelData.game_id
            width: gameGrid.cellWidth - 6; height: gameGrid.cellHeight - 6
            padding: 8
            hoverEnabled: true
            focusPolicy: Qt.ClickFocus
            Accessible.name: modelData.title + ", " + statusLabel.text
            checked: modelData.game_id === page.gameId
            onClicked: { gameGrid.currentIndex = index; page.selectGame(modelData.game_id) }
            background: Rectangle {
                radius: 7
                color: gameButton.down ? Theme.pressed : gameButton.hovered ? Theme.hover : gameButton.checked ? Theme.selected : Theme.surface
                border.color: gameButton.checked || gameButton.activeFocus ? Theme.blue : Theme.border
                border.width: gameButton.activeFocus ? 2 : 1
                Behavior on color { ColorAnimation { duration: Theme.motion(gameButton) } }
            }
            contentItem: RowLayout {
                spacing: 9
                Rectangle {
                    Layout.preferredWidth: 46; Layout.preferredHeight: 32
                    radius: 5; color: Theme.raised
                    SteamCover {
                        anchors.fill: parent
                        url: gameButton.modelData.cover || ""
                        fallbackGlyph: page.mod.icon || "gaming"
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                    Title { text: gameButton.modelData.title; size: 13; Layout.minimumWidth: 0
                        maximumLineCount: 2; elide: Text.ElideRight }
                    Note {
                        id: statusLabel
                        Layout.minimumWidth: 0
                        text: page.gameStatus(gameButton.modelData)
                        size: 11; wrapMode: Text.NoWrap; elide: Text.ElideRight
                        color: gameButton.modelData.running ? Theme.green : Theme.muted
                    }
                }
            }
            ToolTip.visible: hovered && (statusLabel.truncated || modelData.title.length > 35)
            ToolTip.text: modelData.title + " · " + statusLabel.text
            ToolTip.delay: 500
        }
    }
    Note { visible: !page.assistantOpen && !!page.notice; text: page.notice; color: page.warning ? Theme.danger : Theme.green }
    Box {
        visible: !page.assistantOpen && !!page.game.game_id
        GridLayout {
            columns: page.narrow ? 1 : 2; Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true; spacing: 2
                Note { text: page.gameStatus(page.game); size: 11 }
                Title { text: page.source.label || (page.supported ? "Сохранения " + page.game.title : page.game.title || ""); size: 14 }
            }
            Action {
                objectName: "gamingSourceAction"
                visible: page.supported
                selected: !page.connected
                text: page.ticket && page.action === "allow" ? "Проверка папки…" : !page.connected ? "Разрешить доступ" : page.activeJob ? "Отменить" : "Проверить обновление"
                onClicked: !page.connected ? page.chooseFolder(false) : page.issue(page.activeJob ? "cancel":"refresh")
            }
        }
        Choice {
            visible: (page.dataSet.sources?.length || 0) > 1
            Layout.fillWidth: true; Layout.minimumWidth: 0
            model: (page.dataSet.sources || []).map(s=>s.folder)
            currentIndex: (page.dataSet.sources || []).findIndex(s=>s.id === page.sourceId)
            onActivated: i => page.selectGame(page.gameId,page.dataSet.sources[i].id)
        }
        GridLayout {
            Layout.fillWidth: true; columns: page.narrow ? 1 : 2; columnSpacing: 14
            Txt {
                objectName: "gamingImportStatus"
                size: 12
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: "●  " + (!page.supported ? "Профиль отсутствует" : !page.connected ? "Нужно разрешение" :
                    page.activeJob ? (page.messages[page.dataSet.import_stage] || page.messages.indexing) :
                    page.messages[page.job.reason] || page.messages[page.source.state] || "Ожидание")
                color: page.source.state === "error" ? Theme.danger : page.source.state === "ready" ? Theme.green : Theme.amber
            }
            Note {
                text: page.hasData ? "Сохранено " + Theme.observationTime(page.dataSet.ref.saved_at) +
                    (page.dataSet.freshness === "newer_available" ? " · доступен новый сейв" : page.stale ? " · предыдущий снимок" : " · последний доступный сейв") : ""
            }
        }
        Note {
            visible: page.job.reason === "resource_limit" && !!page.dataSet.limit_reason
            text: "Достигнут предел · " + (({memory:"память", disk:"свободное место", timeout:"время разбора",
                expanded:"распакованный поток", compressed:"размер входа", projection:"размер представления", catalog:"больше 4096 объектов в каталоге сохранений"})[page.dataSet.limit_reason] || "")
            color: Theme.amber
        }
        Note {
            objectName: "gamingImportDetail"
            readonly property string versionText: page.dataSet.detected_version ? "Версия " + page.dataSet.detected_version : ""
            readonly property string reasonText: page.job.reason === "unsupported_format" ?
                (page.messages[page.dataSet.limit_reason] || "Проверьте структуру и обязательные поля сохранения") : ""
            readonly property string progressText: page.activeJob && page.job.progress_percent != null &&
                page.dataSet.import_stage === "decoding" ? page.job.progress_percent + "%" : ""
            text: [versionText, reasonText, progressText].filter(v => !!v).join(" · ")
            visible: text.length > 0
        }
        Rectangle {
            visible: page.activeJob && page.dataSet.import_stage === "decoding" && page.job.progress_percent != null
            Layout.fillWidth: true; implicitHeight: 6; radius: 3; color: Theme.raised
            Rectangle { width: parent.width*(page.job.progress_percent || 0)/100; height: 6; radius: 3; color: Theme.blue }
        }
        Note {
            objectName: "gamingCompatibility"
            visible: page.hasData
            readonly property bool verified: !page.dataSet.ref?.limitations?.includes("version_unverified")
            text: "Версия снимка " + (page.dataSet.ref?.game_version || "") +
                  (verified ? " · проверена" : " · структура совместима, версия не проверена")
            color: verified ? Theme.muted : Theme.amber
        }
        Note {
            objectName: "gamingCoverage"
            visible: page.dataSet.ref?.completeness === "partial"
            color: Theme.amber
            text: {
                const reasons = page.dataSet.ref?.limitations || []
                const notes = []
                if (page.dataSet.missing_fields?.length)
                    notes.push("В отдельных записях нет данных для полей «" + page.dataSet.missing_fields.join("», «") + "».")
                if (page.dataSet.empty_sections?.length)
                    notes.push("Нет записей в разделах «" + page.dataSet.empty_sections.join("», «") + "».")
                if (reasons.includes("unresolved_ship")) notes.push("У части кораблей не подтверждена принадлежность к флоту.")
                if (reasons.includes("unresolved_colony")) notes.push("Для части колоний не подтверждена связь с планетой игрока.")
                if (reasons.includes("cycle_missing")) notes.push("Для части модулей не указан цикл или очередь производства.")
                if (reasons.includes("wallet_missing")) notes.push("Не указан баланс кошелька.")
                if (reasons.includes("balance_missing")) notes.push("Не указан баланс счёта станции.")
                if (reasons.includes("comparison_unavailable")) notes.push("Сравнение кампаний недоступно.")
                if (reasons.includes("unresolved_holder_or_participant")) notes.push("Часть персонажей не найдена.")
                return "Снимок неполный. " + (notes.join(" ") || "Для части записей не удалось подтвердить связи.")
            }
        }
    }
    ColumnLayout {
        objectName: "gamingOverview"
        visible: !page.assistantOpen && !!page.game.game_id && page.tab === 0
        Layout.fillWidth: true; spacing: 9
        RowLayout {
            Layout.fillWidth: true
            Title { text: "Игровое состояние"; size: 20 }
            Note { horizontalAlignment: Text.AlignRight; text: page.dataSet.ref?.game_version || "" }
        }
        Note {
            visible: !page.hasData
            text: !page.supported ? "Для чтения сохранений нужен профиль с поддерживаемым декодером." :
                !page.connected ? "Разрешите каталог сохранений один раз, чтобы Marvin мог обновлять снимок автоматически." :
                page.source.state === "error" ? "Снимок не создан. После устранения причины нажмите «Проверить обновление»." :
                "После первого успешного импорта здесь появятся показатели игры."
        }
        GridLayout {
            Layout.fillWidth: true; columns: page.narrow ? 2 : 4; uniformCellWidths: true; columnSpacing: 7
            Repeater {
                model: page.stats?.view.fields || []
                Box {
                    required property int index
                    required property var modelData
                    border.width: 1; pad: 10; spacing: 2
                    Note { text: modelData.label + (modelData.unit ? ", " + modelData.unit : "") }
                    Title { objectName: "gamingMetric-" + index; text: page.showValue(page.stats?.rows[0]?.[index]); size: Math.min(26, Math.max(16, page.width*.026))
                        fontSizeMode: Text.HorizontalFit; minimumPixelSize: 13 }
                }
            }
        }
        GridLayout {
            Layout.fillWidth: true; columns: page.narrow ? 1 : 2; columnSpacing: 8
            Box {
                visible: !!page.focusSection
                Layout.fillHeight: true; Layout.preferredWidth: 230
                Title { text: page.focusSection?.view.title || "" }
                Note { visible: !page.focusSection?.rows.length; text: "Нет сведений" }
                Repeater {
                    model: page.focusSection?.rows[0] || []
                    Note { required property int index; required property var modelData
                        color: index ? Theme.muted : Theme.text; size: index ? 12 : 14
                        text: (index ? page.focusSection.view.fields[index].label+" · " : "") + page.showValue(modelData) }
                }
                Item { Layout.fillHeight: true }
            }
            Box {
                Layout.preferredWidth: 200
                Title { text: "Возможности" }
                Repeater {
                    model: page.game.capabilities || []
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Rule {}
                        RowLayout {
                            Layout.fillWidth: true
                            Note { text: ({snapshots:"Снимки", live_telemetry:"Живая телеметрия",commands:"Игровые команды"})[modelData.kind] || modelData.kind; color: Theme.text }
                            Note { text: modelData.state === "available" ? "Доступно" : modelData.reason === "needs_access" ? "Нужно разрешение" : "Недоступно"
                                color: modelData.state === "available" ? Theme.blue : Theme.muted; horizontalAlignment: Text.AlignRight }
                        }
                    }
                }
            }
        }
    }
    Box {
        visible: !page.assistantOpen && page.tab === 1 && !!page.game.game_id
        RowLayout {
            Layout.fillWidth: true
            Title { text: "Данные снимка"; size: 20 }
            Action { visible: page.stale && !page.activeJob; text: "К свежим данным"; onClicked: { page.resetRows(); page.refresh() } }
        }
        Note { visible: !page.hasData; text: "Представления появятся после первого успешно разобранного снимка." }
        GridLayout {
            visible: page.hasData
            columns: page.narrow ? 2 : 3; Layout.fillWidth: true; columnSpacing: 6
            Choice {
                objectName: "gamingView"
                Layout.fillWidth: true; Layout.minimumWidth: 0
                Accessible.name: "Представление"
                model: (page.dataSet.views || []).map(v=>v.title)
                currentIndex: (page.dataSet.views || []).findIndex(v=>v.id===page.viewId)
                onActivated: i=>{ page.viewId = page.dataSet.views[i].id; page.resetRows(); page.refresh() }
            }
            Entry {
                id: search
                objectName: "gamingSearch"
                Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.columnSpan: page.narrow ? 2 : 1
                Layout.row: page.narrow ? 1 : 0; Layout.column: page.narrow ? 0 : 1
                placeholderText: "Поиск по названию или коду"; maximumLength: 128
                onTextEdited: { page.currentPage = 0; page.record = -1; typing.restart() }
            }
            Choice {
                objectName: "gamingFilter"
                Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.row: 0; Layout.column: page.narrow ? 1 : 2
                Accessible.name: "Фильтр"
                model: ["Все записи"].concat((page.dataSet.choices || []).map(c=>c.label+" · "+page.showValue(c.value)))
                currentIndex: page.filterBy ? (page.dataSet.choices || []).findIndex(c=>c.field===page.filterBy.field && c.value===page.filterBy.value)+1 : 0
                onActivated: i=>{
                    const c = page.dataSet.choices[i-1]
                    page.filterBy = i ? {field:c.field, op:"eq", value:c.value} : null
                    page.currentPage = 0
                    page.record = -1
                    page.refresh()
                }
            }
        }
        ColumnLayout {
            visible: page.hasData
            Layout.fillWidth: true
            spacing: 6
            RowLayout {
                Layout.fillWidth: true; uniformCellSizes: true
                Repeater {
                    model: (page.view.fields || []).slice(0,3)
                    Note { required property var modelData; required property int index
                        size: 11; text: modelData.label + (modelData.unit ? ", " + modelData.unit : "")
                        horizontalAlignment: index === 2 ? Text.AlignRight : Text.AlignLeft }
                }
            }
            Rule {}
            Repeater {
                model: page.dataSet.rows || []
                ColumnLayout {
                    id: recordLine
                    required property var modelData; required property int index
                    Layout.fillWidth: true
                    RowLayout {
                        Layout.fillWidth: true; uniformCellSizes: true
                        Button {
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            objectName: "gamingRow" + recordLine.index
                            text: page.showValue(recordLine.modelData[0] ?? recordLine.modelData[1])
                            background: Rectangle { radius: 5; color: parent.hovered || parent.visualFocus ? Theme.hover : "transparent" }
                            contentItem: Txt { text: parent.text; color: Theme.blue; size: 13; wrapMode: Text.WrapAnywhere }
                            onClicked: { page.record = recordLine.index; closeRecord.forceActiveFocus() }
                        }
                        Repeater {
                            model: recordLine.modelData.slice(1,3)
                            Note { required property var modelData; required property int index
                                text: page.showValue(modelData); color: Theme.text; size: 13
                                horizontalAlignment: index === 1 ? Text.AlignRight : Text.AlignLeft }
                        }
                    }
                    Rule {}
                }
            }
            Note { visible: !page.dataSet.matches; text: "По фильтру ничего не найдено" }
            RowLayout {
                Layout.fillWidth: true
                Note { text: page.dataSet.matches ? (page.currentPage*4+1)+"–"+Math.min(page.currentPage*4+4,page.dataSet.matches)+" из "+page.dataSet.matches : "0 записей" }
                Action { text:"Назад"; enabled: page.currentPage>0; onClicked: { page.record=-1; page.currentPage--; page.refresh() } }
                Action { text:"Далее"; enabled: (page.currentPage+1)*4<page.dataSet.matches; onClicked: { page.record=-1; page.currentPage++; page.refresh() } }
            }
        }
    }
    Box {
        visible: !page.assistantOpen && page.tab === 1 && page.record >= 0 && !!page.dataSet.rows?.[page.record]
        border.width: 1
        RowLayout {
            Layout.fillWidth: true
            Title { text: "Подробности записи" }
            Action { id: closeRecord; text:"Закрыть"; onClicked: page.record = -1 }
        }
        Repeater {
            model: page.record >= 0 ? (page.view.fields || []) : []
            RowLayout {
                required property int index; required property var modelData
                Layout.fillWidth: true
                Note { text: modelData.label }
                Note { color: Theme.text; text: page.showValue(page.dataSet.rows?.[page.record]?.[index]) + (modelData.unit ? " " + modelData.unit : "") }
            }
        }
    }
    FolderDialog {
        id: picker
        objectName: "gamingFolderDialog"
        property bool installation: false
        property string gameId: ""
        title: (installation ? "Папка игры · " : "Разрешить чтение сохранений · ") + (page.game.title || "")
        acceptLabel: installation ? "Выбрать" : "Разрешить чтение"
        onAccepted: {
            if (!page.allowed || gameId !== page.gameId || !selectedFolder.toString()) return
            page.issue(installation ? "install" : "allow", {folder:selectedFolder.toString()})
        }
        onRejected: if (page.allowed) { page.warning = false; page.notice = "Выбор папки отменён." }
    }
    Box {
        visible: !page.assistantOpen && page.tab === 2 && !!page.game.game_id
        Title { text: "Источники"; size: 20 }
        SettingRow {
            Layout.fillWidth: true; title:"Обнаружение игры"; titleSize: 14; descriptionSize: 12
            description: page.gameStatus(page.game)
            Action { visible: page.supported; text:"Указать папку игры"; onClicked: page.chooseFolder(true) }
        }
        ColumnLayout {
            id: x4
            objectName: "gamingX4"
            visible: page.gameId === "x4" && !!page.dataSet.x4
            Layout.fillWidth: true
            spacing: 9
            property string confirm: ""
            property string targetPath: ""
            readonly property var info: page.dataSet.x4 || ({})
            readonly property bool installed: !!info.root
            readonly property string path: info.root || (info.paths?.length === 1 ? info.paths[0] : installations.currentText)
            function plan(verb) { targetPath = path; confirm = verb }
            onVisibleChanged: if (!visible) confirm = ""
            Rule {}
            RowLayout {
                Layout.fillWidth: true
                Tile { glyph:"gaming"; implicitWidth:30; implicitHeight:30 }
                ColumnLayout {
                    Layout.fillWidth:true; spacing:2
                    Title { text:"X4 · Живые данные" + (x4.installed ? "  ·  "+x4.info.version : "") }
                    Note { text:x4.info.status || ""; color: Theme.blue }
                }
            }
            Note {
                text:x4.info.testing ? "PR Testing · выберите отдельную установку или виртуальную машину и копию сохранения. Удалите мод до выхода из тестового профиля."
                                     : "Тестовый комплект для Steam 9.00 Hotfix 1. До проверки в игре доступны только чтения."
            }
            Choice {
                id: installations
                visible: !x4.installed && model.length > 1
                Layout.fillWidth:true; Layout.minimumWidth:0
                model:x4.info.paths || []
                currentIndex:-1
                displayText:currentIndex < 0 ? "Выберите установку X4" : currentText
            }
            Note { text:x4.path || "Укажите папку с X4.exe кнопкой выше."; wrapMode:Text.WrapAnywhere }
            Flow {
                Layout.fillWidth:true; spacing:6; visible:!x4.confirm
                Action { text:"Восстановить"; visible:!!x4.info.repair; onClicked:x4.plan("repair") }
                Action { objectName:"x4Install"; selected:true; visible:!x4.info.repair && !!x4.path
                    text:x4.installed ? "Обновить мод" : "Установить мод"; onClicked:x4.plan("install") }
                Action { visible:x4.installed && !x4.info.repair; text:x4.info.enabled ? "Отключить мост" : "Включить мост"
                    onClicked:page.issue(x4.info.enabled ? "x4_disable" : "x4_enable") }
                Action { visible:!!x4.info.rollback && !x4.info.repair; text:"Откатить"; onClicked:x4.plan("rollback") }
                Action { visible:x4.installed && !x4.info.repair; variant:"danger"; text:"Удалить мод"; onClicked:x4.plan("remove") }
            }
            ColumnLayout {
                visible:!!x4.confirm; Layout.fillWidth:true
                Title { text:({install:"Установить комплект 1.0.0-rc1 и включить сбор?", rollback:"Вернуть предыдущую версию?",
                        remove:"Удалить мод, DLL и историю подключения?", repair:"Завершить восстановление?"})[x4.confirm] || "" }
                Note { text:"Закройте X4. Изменятся только extensions/marvin_x4 и MarvinX4.dll рядом с X4.exe. Сохраните резервную копию игры. Возможна отметка modified. Удаление её не снимает." }
                Note { text:"Для загрузки DLL требуется выключенный Protected UI Mode. Эта настройка влияет на все моды. Marvin не меняет её. С включённой защитой используйте сохранения." }
                Flow {
                    Layout.fillWidth:true; spacing:6
                    Action { text:"Подтвердить"; selected:true; enabled:x4.targetPath === x4.path
                        onClicked:{ page.issue("x4_"+x4.confirm, {folder:x4.targetPath}); x4.confirm="" } }
                    Action { text:"Отмена"; onClicked:x4.confirm="" }
                }
            }
            ColumnLayout {
                Layout.fillWidth:true; visible:x4.installed && !x4.info.repair
                Note { text:"Для ChatGPT раскройте нужные потоки ниже и включите выдачу через MCP. Для приказов нужны «Управление», разрешение Operations и локальное решение. Рыночные сделки закрыты до проверки цены." }
                Note { text:"В фокусе до двух кораблей и двух станций. Укажите игровые числовые ID через запятую. Первым укажите перевозчика. Пустое поле оставляет автоматический выбор." }
                GridLayout {
                    Layout.fillWidth:true; columns:page.narrow ? 1 : 2
                    Entry { id:ships; Layout.fillWidth:true; Layout.minimumWidth:0; placeholderText:"Корабли"; Accessible.name:placeholderText; text:(x4.info.focus?.ships || []).join(",") }
                    Entry { id:stations; Layout.fillWidth:true; Layout.minimumWidth:0; placeholderText:"Станции"; Accessible.name:placeholderText; text:(x4.info.focus?.stations || []).join(",") }
                    Entry { id:ware; Layout.fillWidth:true; Layout.minimumWidth:0; placeholderText:"Код товара"; Accessible.name:placeholderText; text:x4.info.focus?.ware || "" }
                    Entry { id:production; Layout.fillWidth:true; Layout.minimumWidth:0; placeholderText:"ID модуля"; Accessible.name:placeholderText; text:x4.info.focus?.module || "" }
                }
                Action { text:"Обновить выбор"; onClicked:page.issue("x4_focus",{condition:{
                    ships:ships.text.trim(),stations:stations.text.trim(),ware:ware.text.trim(),module:production.text.trim()}}) }
            }
        }
        Rule {}
        SettingRow {
            Layout.fillWidth: true; title:"Потоки данных"; titleSize:14; descriptionSize:12
            description:"Все игры · сбор и локальный просмотр. Выдача через MCP включается отдельно."
            Action { objectName:"gamingConnectToggle"; text:page.addingStream ? "Отмена" : "Подключить"; onClicked:page.addingStream = !page.addingStream }
        }
        ColumnLayout {
            Layout.fillWidth:true; visible:page.addingStream
            Choice {
                id:driver
                Layout.fillWidth:true; Layout.minimumWidth:0
                readonly property string catalog: JSON.stringify(page.dataSet.adapters || [])
                readonly property var choices: JSON.parse(catalog)
                readonly property var entry: choices[currentIndex] || ({})
                readonly property bool api: entry.transport === "api"
                model: choices.map(a=>a.title)
            }
            Note { visible:!driver.api; text:"Код игры, идентификатор поставщика и поток из интерфейса игры" }
            Entry { id:gameKey; visible:!driver.api; Layout.fillWidth:true; text:page.gameId; Accessible.name:"Код игры" }
            Entry { id:providerKey; objectName:"gamingProducer"; visible:!driver.api; Layout.fillWidth:true; placeholderText:"Поставщик"; Accessible.name:"Поставщик" }
            Entry { id:streamKey; visible:!driver.api; Layout.fillWidth:true; text:"main"; Accessible.name:"Поток" }
            Note { text:driver.api ? driver.entry.hint
                        : driver.entry.transport === "private" ? "Укажите до 8 потоков через запятую. HTTPS или HTTP на 127.0.0.1. Ключ задаётся в окружении Marvin."
                        : "Полный путь к журналу JSONL или NDJSON. Marvin будет читать только этот файл." }
            Entry { id:location; objectName:"gamingLocation"; visible:!driver.api; Layout.fillWidth:true; Accessible.name:"Адрес или путь" }
            Action {
                objectName:"gamingConnect"; text:"Разрешить сбор"; selected:true
                enabled:!!driver.entry.id && (driver.api || !!(gameKey.text && providerKey.text && streamKey.text && location.text))
                onClicked:page.issue("connect",{game_id:gameKey.text,producer:driver.api ? "" : providerKey.text,
                    streams:driver.api ? driver.entry.streams : streamKey.text.split(",").map(s=>s.trim()),
                    folder:driver.api ? "" : location.text,adapter:driver.entry.id})
            }
        }
        Repeater {
            model:page.dataSet.connections || []
            ColumnLayout {
                id:line
                required property var modelData
                readonly property var point:modelData.point
                Layout.fillWidth:true
                Rule {}
                SettingRow {
                    Layout.fillWidth:true; title:line.modelData.title+" · "+(line.modelData.label || line.modelData.game); titleSize:14; descriptionSize:12
                    description:line.modelData.producer+" / "+line.modelData.stream+" · "+
                        (({paused:"Сбор приостановлен",waiting:"Ожидание данных",ready:"Подключено",gap:"Разрыв истории",
                           stale:"Устарело",incompatible:"Несовместимый формат",limited:"Пауза по лимиту",
                           denied:"Нет доступа"})[line.modelData.status] || "Нет связи")
                    Action { text:page.expandedStream === line.modelData.id ? "Свернуть" : "Подробнее"
                        onClicked:{page.expandedStream = page.expandedStream === line.modelData.id ? "" : line.modelData.id; page.removingStream=""} }
                }
                ColumnLayout {
                    visible:page.expandedStream === line.modelData.id; Layout.fillWidth:true
                    Note { text:"Бюджет потока · 128 записей / 256 КиБ за запрос · 1024 ключа · 24 576 записей истории" }
                    Note { visible:line.modelData.rights.local
                        text:line.point.observed ? "Кампания "+(line.point.campaign || "неизвестна")+" · ветка "+(line.point.branch || "неизвестна")
                              +" · сеанс "+(line.point.session || "неизвестен")+"\nПоследнее наблюдение · "+new Date(line.point.observed).toLocaleString(Qt.locale("ru_RU"), "dd.MM.yyyy HH:mm:ss")
                              +(line.point.gap ? " · есть разрыв" : "")+(line.point.complete ? "" : " · частичные данные") : "Нет подтверждённых данных" }
                    GridLayout {
                        Layout.fillWidth:true; columns:page.narrow ? 1 : 2
                        visible:(line.modelData.facts || []).length > 0
                        Repeater {
                            model:line.modelData.facts || []
                            RowLayout {
                                required property var modelData
                                Layout.fillWidth:true; spacing:8
                                Note { text:modelData.subject; wrapMode:Text.WrapAnywhere; visible:line.modelData.producer !== "marvin_x4" }
                                Title { text:String(modelData.value)+" "+modelData.unit; color:Theme.blue; size:14; wrapMode:Text.WrapAnywhere }
                            }
                        }
                    }
                    Repeater {
                        model:["collect","local","external","notify","refresh"].concat(line.modelData.actions)
                        SettingRow {
                            id: permissionRow
                            required property string modelData
                            Layout.fillWidth:true; titleSize:14
                            title:({collect:"Сбор",local:"Локальный просмотр",external:"Выдача через MCP",
                                notify:"Значимые события",refresh:"Удалённая сверка"})[modelData] ||
                                ("Планы · "+(line.modelData.labels?.[modelData] || modelData))
                            Switcher { objectName:"gamingPermit-"+modelData; label:permissionRow.title; checked:!!line.modelData.rights[modelData]
                                onClicked:page.issue("permit",{source_id:line.modelData.source_id,stream:line.modelData.stream,right:modelData,enabled:!line.modelData.rights[modelData]}) }
                        }
                    }
                    Action { visible:page.removingStream !== line.modelData.id; variant:"danger"; text:"Отозвать доступ"
                        onClicked:page.removingStream=line.modelData.id }
                    Note { visible:page.removingStream === line.modelData.id; text:"Остановить все потоки этого подключения и удалить их историю?" }
                    Flow {
                        Layout.fillWidth:true; spacing:6; visible:page.removingStream === line.modelData.id
                        Action { variant:"danger"; text:"Удалить"; onClicked:page.issue("disconnect",{source_id:line.modelData.source_id}) }
                        Action { text:"Отмена"; onClicked:page.removingStream="" }
                    }
                }
            }
        }
        Rule {}
        Title { text: "Каталог сохранений"; size: 14 }
        Note { text: page.dataSet.folder || (page.supported ? "Выберите папку. Чтение ограничено сохранениями этой игры." : "Профиль отсутствует.") }
        Repeater {
            model: (page.dataSet.folders || []).filter(p=>!(page.dataSet.sources || []).some(s=>s.folder===p))
            GridLayout {
                required property string modelData
                Layout.fillWidth: true; columns: page.narrow ? 1 : 2
                Note { text: modelData }
                Action { objectName:"gamingAllowSuggested"; text:"Разрешить доступ"; selected: true; onClicked: page.issue("allow",{folder:modelData}) }
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 6
            Action { visible: page.supported; text: page.connected ? "Добавить каталог" : "Выбрать каталог"
                onClicked: page.chooseFolder(false) }
            Action { objectName:"gamingRevoke"; visible: page.connected; variant:"danger"; text: "Отозвать доступ"; onClicked: page.confirming = true }
        }
        Note { visible: page.confirming; text:"Остановить импорт и удалить снимки этого каталога из Marvin? Сохранения игры останутся на месте." }
        RowLayout {
            visible: page.confirming
            Action { objectName:"gamingConfirmRevoke"; text:"Отозвать"; variant:"danger"; onClicked: page.issue("revoke") }
            Action { text:"Не отзывать"; onClicked: page.confirming = false }
        }
        ColumnLayout {
            Layout.fillWidth: true; visible: page.connected; spacing: 10
            Rule {}
            SettingRow {
                Layout.fillWidth: true; title:"Автоматическое обновление"; titleSize:14; descriptionSize:12
                description:"Разбор после завершения записи"
                Switcher { label:"Автоматическое обновление"; checked: !!page.dataSet.automatic
                    onClicked: page.issue("automatic",{enabled:!page.dataSet.automatic}) }
            }
            SettingRow {
                Layout.fillWidth: true; title:"Удалённая сверка"; titleSize:14; descriptionSize:12
                description:"Разрешить запрос обновления через MCP"
                Switcher { label:"Удалённая сверка"; checked: !!page.dataSet.remote
                    onClicked: page.issue("remote",{enabled:!page.dataSet.remote}) }
            }
            Rule {}
            Action {
                objectName:"gamingBudget"; text:"Бюджет обработки"; variant:"link"
                glyph: page.editing ? "caret-down":"caret-right"
                onClicked: page.editing = !page.editing
            }
            GridLayout {
                visible: page.editing; Layout.fillWidth: true
                columns: page.narrow ? 1 : 2; columnSpacing: 9; rowSpacing: 8
                Repeater {
                    id: inputs
                    model: page.budgets
                    ColumnLayout {
                        required property var modelData
                        property alias input: editor
                        Layout.fillWidth: true
                        Title { text: modelData[1]+", "+modelData[5]; size: 14 }
                        Entry {
                            id: editor
                            objectName:"gamingLimit"+modelData[0]
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            Accessible.name: modelData[1]
                            text: String(page.dataSet.budget?.[modelData[0]] ?? modelData[2])
                            color: acceptableInput ? Theme.text : Theme.danger
                            validator: IntValidator { bottom: modelData[3]; top: modelData[4]; locale:"C" }
                        }
                        Note { text: "По умолчанию " + modelData[2] + " · действует " + (page.dataSet.effective?.[modelData[0]] ?? "—")
                                + " · пределы " + modelData[3] + "–" + modelData[4] }
                    }
                }
            }
            Flow {
                visible: page.editing; Layout.fillWidth: true; spacing: 6
                Action { text: "Сохранить бюджет"; selected:true; onClicked: page.saveLimits() }
                Action { text:"По умолчанию"; onClicked: {
                    for (let i=0;i<page.budgets.length;++i) inputs.itemAt(i).input.text = String(page.budgets[i][2])
                    page.issue("budget",{budget:{}})
                } }
            }
            Note { visible: page.editing; text: page.activeJob ? "Текущий импорт выполняется с прежними пределами." :
                !page.dataSet.effective ? "Недостаточно свободной памяти или места на диске." :
                "Изменения применятся к следующему импорту. Действующие пределы учитывают свободную память и место на диске." }
        }
        Rule {}
        GrantRow { Layout.fillWidth: true; grantName:"gaming_read" }
    }
}
