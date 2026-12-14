pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: view
    objectName: "fileAnalysisAnalytics"
    required property string selection
    required property string folder
    required property var scopes
    required property bool running
    signal scopeChosen(string token)
    signal storageRequested()
    property string ticket: ""
    property string actionTicket: ""
    property string actionError: ""
    property string requestId: ""
    property string adminScope: ""
    readonly property bool elevated: !!adminScope
    property string directory: "."
    property int tab: 0
    property bool largestDirectories: false
    property int offset: 0
    property double revision: 0
    property string query: ""
    property string selectedPath: ""
    property var result: ({})
    property string lastDefault: ""
    property bool retriedRevision: false
    property string pageNotice: ""
    property bool initialized: false
    readonly property bool shown: visible && !!Window.window && Window.window.visible && Window.window.visibility !== Window.Minimized
    function allowed(name) { return panel.grants.some(g => g.name === name && g.enabled) }
    readonly property bool readable: running && allowed("system_file_metadata")
    readonly property bool canStart: readable && !!selection && allowed("jobs")
    readonly property bool canChange: !elevated && readable && allowed("operations") && allowed("system_file_changes")
    readonly property bool active: ["queued", "running", "paused", "deferred"].includes(result.state)
    readonly property bool working: result.state === "running"
    readonly property bool deferred: ["queued", "paused", "deferred"].includes(result.state)
    readonly property var summary: result.summary || null
    readonly property var rows: readable ? result.items || [] : []
    readonly property var selectedRow: rows.find(r => r.path === selectedPath) || null
    readonly property var coverage: result.coverage || ({})
    readonly property bool partial: result.visibility === "partial" || !!summary?.partial
        || ["cancelled", "resource_limit"].includes(result.state)
        || ["inaccessible_directories", "inaccessible_files", "policy_excluded", "reparse_excluded", "changed_entries", "io_errors", "visibility_excluded"].some(k => coverage[k] > 0)
    readonly property var volume: result.volume_space || null
    readonly property string kind: tab ? "files" : largestDirectories ? "directories" : "children"
    readonly property color statusInk: result.error || ["failed", "unverified"].includes(result.state) ? Theme.danger
        : partial || deferred ? Theme.amber : working ? Theme.blue : Theme.green
    readonly property string stateText: result.prompting ? "Ожидаем подтверждения Windows" : working ? "Проверяем файлы" : deferred ? "Анализ отложен"
        : result.state === "completed" ? (partial ? "Завершено с пропусками" : "Анализ завершён")
        : result.state === "cancelled" ? "Остановлено"
        : result.state === "resource_limit" ? "Достигнут лимит ресурсов"
        : result.state === "unverified" ? "Нужен новый анализ"
        : result.state === "failed" || result.error ? "Не удалось выполнить анализ" : ""
    readonly property string stateDetail: result.prompting ? "Подтвердите UAC для выбранной области" : working ? "Прошло " + duration(result.timings?.elapsed_seconds) + " · проверяем область"
        : deferred ? ({user_active: "Начнём, когда вы закончите работу", fullscreen: "Ждём завершения игры или полноэкранного приложения",
            system_load: "Ждём снижения нагрузки", memory_pressure: "Недостаточно свободной памяти", load_unavailable: "Проверяем, свободен ли компьютер"})[result.reason] || "Запрос сохранён. Можно запустить сейчас или отменить."
        : result.state === "cancelled" ? "Обход остановлен"
        : partial ? "Доступны результаты по проверенной части" : "Доступная область проверена"
    readonly property string coverageText: {
        let parts = []
        if (coverage.inaccessible_directories) parts.push("Недоступно каталогов: " + number(coverage.inaccessible_directories))
        if (coverage.inaccessible_files) parts.push("недоступно файлов: " + number(coverage.inaccessible_files))
        if (coverage.reparse_excluded) parts.push("ссылок и особых путей пропущено: " + number(coverage.reparse_excluded))
        if (coverage.policy_excluded) parts.push("защищённых путей исключено: " + number(coverage.policy_excluded))
        if (coverage.changed_entries || coverage.visibility_excluded) parts.push("изменившихся записей исключено: " + number((coverage.changed_entries || 0) + (coverage.visibility_excluded || 0)))
        if (coverage.io_errors) parts.push("ошибок чтения: " + number(coverage.io_errors))
        if (result.state === "cancelled") parts.unshift("Обход остановлен до завершения")
        if (result.state === "resource_limit") parts.unshift("Для полного обхода не хватило ресурсов")
        return parts.length ? parts.join(" · ") + ". Пропущенные данные не включены в суммы." : ""
    }
    readonly property string unavailableText: !running ? "Подсистема System выключена."
        : !readable ? "Разрешите анализ файлов в локальных настройках доступа Marvin."
        : !selection ? "Выберите диск или каталог. Область анализа задаёте вы."
        : result.state === "expired" || result.error === "snapshot_expired" ? "Результаты этого сеанса уже освобождены. Запустите анализ снова."
        : result.state === "unverified" ? "Доступ или содержимое области изменились. Для безопасного просмотра нужен новый анализ."
        : result.error ? Theme.error(result.error)
        : result.state === "failed" ? "Анализ прерван. Код ошибки: " + (result.diagnostic || result.reason || "source_unavailable")
        : result.state === "resource_limit" ? "Не хватило памяти. Выберите папку меньшего размера."
        : result.state === "cancelled" ? "Анализ отменён."
        : "Результаты появятся после проверки выбранной области."
    readonly property var categoryStyles: [
        {key: "applications", label: "Приложения", ink: Theme.blue},
        {key: "archives", label: "Архивы", ink: "#c2a9ff"},
        {key: "video", label: "Видео", ink: Theme.green},
        {key: "images", label: "Изображения", ink: "#80d5c5"},
        {key: "documents", label: "Документы", ink: Theme.amber},
        {key: "audio", label: "Аудио", ink: "#da9dba"},
        {key: "temporary", label: "Временные файлы", ink: Theme.danger},
        {key: "other", label: "Прочее", ink: Theme.muted}
    ]
    readonly property var categories: categoryStyles.map(c => Object.assign({}, c, {bytes: summary?.category_bytes?.[c.key] ?? 0})).filter(c => c.bytes > 0)
    readonly property var crumbs: {
        let items = [{path: ".", name: folder || "Область"}], path = ""
        if (directory !== ".") directory.split("\\").forEach(part => {
            path = path ? path + "\\" + part : part
            items.push({path: path, name: part})
        })
        return items
    }
    function number(n) { return typeof n === "number" ? n.toLocaleString(Qt.locale("ru_RU"), "f", 0) : "—" }
    function size(n) {
        if (typeof n !== "number") return {value: "—", unit: ""}
        let i = 0, value = n
        while (Math.abs(value) >= 1024 && i < 4) { value /= 1024; ++i }
        return {value: value.toLocaleString(Qt.locale("ru_RU"), "f", i ? 1 : 0), unit: ["Б", "КиБ", "МиБ", "ГиБ", "ТиБ"][i]}
    }
    function bytes(n) { const value = size(n); return value.value + (value.unit ? " " + value.unit : "") }
    function duration(seconds) {
        if (typeof seconds !== "number") return "—"
        const value = Math.floor(seconds)
        return (value >= 3600 ? Math.floor(value / 3600) + ":" : "")
            + String(Math.floor(value / 60) % 60).padStart(2, "0") + ":" + String(value % 60).padStart(2, "0")
    }
    function name(path) { return path.split("\\").pop() || path }
    function absolute(path) { return path === "." ? folder : folder.replace(/[\\/]+$/, "") + "\\" + path }
    function share(row) { return summary?.logical_bytes > 0 ? 100 * row.logical_bytes / summary.logical_bytes : null }
    function percent(row) { const n = share(row); return n === null ? "—" : n.toLocaleString(Qt.locale("ru_RU"), "f", 1) + "%" }
    function fetch(action) {
        if (!shown || !readable || !selection) return
        const data = {scope_id: selection, action: action || "read", directory: directory, view: kind,
            offset: offset, revision: offset ? revision : 0, query: query, candidates: tab === 2}
        if (elevated) data.elevated = true
        if (requestId && action !== "analyze") data.request_id = requestId
        if (action === "analyze") data.refresh = true
        ticket = panel.inspectPage("file_analysis", data)
        if (elevated && action === "analyze") requestId = ticket.slice(8)
    }
    function releaseAdmin() {
        if (!adminScope) return
        if (requestId) panel.inspectPage("file_analysis", {scope_id: adminScope, action: "release", elevated: true, request_id: requestId})
        adminScope = ""; requestId = ""; ticket = ""; result = ({}); selectedPath = ""
    }
    function analyze(asAdmin) {
        if (!canStart || ticket || elevated) return
        if (asAdmin) adminScope = selection
        directory = "."; offset = 0; revision = 0; query = ""; search.text = ""
        requestId = ""; pageNotice = ""; actionError = ""; retriedRevision = false
        result = ({}); selectedPath = ""
        fetch("analyze")
    }
    function changeView(index) {
        tab = index; offset = 0; revision = 0; selectedPath = ""; pageNotice = ""
        fetch("read")
    }
    function openDirectory(path) {
        directory = path; offset = 0; revision = 0; query = ""; search.text = ""; tab = 0
        largestDirectories = false; selectedPath = ""; pageNotice = ""; fetch("read")
    }
    function up() {
        if (directory === ".") return
        const parts = directory.split("\\"); parts.pop(); openDirectory(parts.join("\\") || ".")
    }
    function reset() {
        if (!initialized) return
        releaseAdmin()
        refresh.stop(); searchDelay.stop(); ticket = ""; requestId = ""; result = ({})
        directory = "."; offset = 0; revision = 0; selectedPath = ""; pageNotice = ""; actionError = ""
        query = ""; search.text = ""; retriedRevision = false
        if (shown && readable && selection) refresh.restart()
    }
    function prepareCandidate() {
        if (!selectedRow?.temporary_candidate || !canChange || result.state !== "completed") return
        actionError = ""
        actionTicket = panel.inspectPage("local_file_action", {method: "delete", root: folder,
            scope_id: selection, path: selectedRow.path, scan: requestId})
    }
    onSelectionChanged: reset()
    onVisibleChanged: if (initialized && !visible) releaseAdmin()
    Component.onDestruction: if (initialized && adminScope) releaseAdmin()
    onFolderChanged: reset()
    onReadableChanged: if (initialized) { if (!readable) reset(); else refresh.restart() }
    onShownChanged: if (initialized) { if (shown) refresh.restart(); else { if (!Window.window || !Window.window.visible) releaseAdmin(); ticket = ""; result = ({}); selectedPath = ""; refresh.stop(); searchDelay.stop() } }
    onScopesChanged: {
        const chosen = scopes.find(s => s.default)?.id || ""
        if (initialized && lastDefault && chosen && chosen !== lastDefault && scopes.some(s => s.id === lastDefault)) scopeChosen(chosen)
        lastDefault = chosen
    }
    Component.onCompleted: { initialized = true; lastDefault = scopes.find(s => s.default)?.id || ""; refresh.restart() }
    Timer { id: refresh; interval: 0; onTriggered: view.fetch("read") }
    Timer { id: searchDelay; interval: 180; onTriggered: { view.query = search.text; view.offset = 0; view.revision = 0; view.fetch("read") } }
    Timer {
        interval: view.active && !view.query && view.tab !== 2 ? 600 : 5000; repeat: true
        running: view.shown && view.readable && !!view.selection && !!view.requestId
        onTriggered: if (!view.ticket) view.fetch("read")
    }
    Connections {
        target: panel
        function onInspectionPulse() { if (view.shown && view.readable && !view.ticket && !view.requestId) refresh.restart() }
        function onInspectionReady(id, data) {
            if (id === view.actionTicket) { view.actionTicket = ""; view.actionError = data.error ? Theme.error(data.error) : ""; return }
            if (id !== view.ticket || !view.readable || !view.shown) return
            view.ticket = ""
            if (data.error === "snapshot_revision_changed" && !view.retriedRevision) {
                view.offset = 0; view.revision = 0; view.retriedRevision = true
                view.pageNotice = "Снимок изменился. Показана первая страница."
                refresh.restart(); return
            }
            view.retriedRevision = false
            view.result = data
            if (view.elevated && data.state === "cancelled") {
                view.requestId = ""; view.adminScope = ""
            }
            if (data.request_id) view.requestId = data.request_id
            view.revision = data.revision || 0
            if (!view.rows.some(r => r.path === view.selectedPath)) view.selectedPath = view.rows[0]?.path || ""
            table.currentIndex = Math.max(0, view.rows.findIndex(r => r.path === view.selectedPath))
        }
    }
    spacing: 14
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: "Анализ файлов"; size: 24; strong: true }
        Txt { visible: view.width > 850; text: "Размеры и содержимое выбранной области"; color: Theme.muted; size: 13 }
        MarvinButton { objectName: "analysis-volumes"; text: "Накопители"; glyph: "hard-drives"; variant: "link"; typeSize: 13; onClicked: view.storageRequested() }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: view.elevated ? "Локальный анализ с правами администратора" : "Диск или каталог"
            color: view.elevated ? Theme.amber : Theme.muted; size: 13 }
        MarvinButton { objectName: "analysis-admin"; visible: Qt.platform.os === "windows"
            text: view.elevated ? "Завершить сеанс" : "Анализ с правами администратора"
            glyph: "shield-check"; variant: "link"; typeSize: 13
            enabled: view.elevated || (view.canStart && !view.ticket && !view.active)
            hint: view.elevated ? "Освободить снимок и закрыть исполнитель" : "Windows запросит UAC только для анализа выбранной области NTFS. Снимок виден только здесь."
            onClicked: view.elevated ? view.reset() : view.analyze(true) }
    }
    GridLayout {
        Layout.fillWidth: true; columns: view.width > 670 ? 3 : 1; columnSpacing: 10; rowSpacing: 8
        Choice {
            id: scopeChoice; objectName: "fileScopeChoice"
            Layout.fillWidth: true; Layout.maximumWidth: view.width > 1050 ? 670 : Infinity
            model: view.scopes.length ? view.scopes.map(s => s.path) : ["Выберите область анализа"]
            currentIndex: Math.max(0, view.scopes.findIndex(s => s.id === view.selection))
            enabled: view.running && view.scopes.length > 0
            onActivated: index => view.scopeChosen(view.scopes[index].id)
        }
        RowLayout {
            spacing: 8
            MarvinButton { objectName: "analysis-start"; glyph: "arrows-clockwise"; variant: "primary"
                text: view.working ? "Идёт анализ…" : view.deferred ? "Анализировать сейчас" : view.summary ? "Анализировать снова" : "Анализировать"
                enabled: !view.elevated && view.canStart && !view.ticket && !view.working
                spinning: view.working; onClicked: view.analyze() }
            MarvinButton { objectName: "analysis-cancel"; visible: view.active; text: "Отменить"; enabled: !!view.requestId && !view.ticket
                onClicked: view.fetch("cancel") }
        }
        MarvinButton { objectName: "analysis-choose"; glyph: "folder-open"; hint: "Выбрать другую папку или диск"; text: "Выбрать…"
            enabled: view.running; onClicked: panel.chooseFiles() }
    }
    RowLayout {
        visible: !!view.volume; Layout.fillWidth: true; spacing: 12
        Bar { visible: view.width > 590; Layout.preferredWidth: 125; implicitHeight: 4; ink: Theme.blue
            value: view.volume?.capacity > 0 ? 100 * view.volume.used / view.volume.capacity : 0 }
        Txt { Layout.fillWidth: true; size: 12; color: Theme.muted
            text: view.volume ? view.bytes(view.volume.used) + " занято · " + view.bytes(view.volume.free) + " свободно из "
                + view.bytes(view.volume.capacity) + " · " + Theme.observationTime(new Date(view.volume.observed_at * 1000)) : "" }
    }
    Notice { visible: view.readable && !!view.selection && !view.allowed("jobs"); Layout.fillWidth: true; warning: true
        message: "Результаты можно просматривать. Для нового анализа разрешите задачи в локальных настройках доступа." }
    Card {
        visible: !view.summary; Layout.fillWidth: true; pad: view.width < 600 ? 22 : 30; spacing: 12
        RowLayout {
            Layout.fillWidth: true; spacing: 16
            Tile { glyph: view.deferred ? "clock" : view.working ? "magnifying-glass" : view.result.state === "unverified" || !view.readable ? "shield-check" : "folder-open"
                ink: view.deferred ? Theme.amber : Theme.blue; implicitWidth: 48; implicitHeight: 48 }
            ColumnLayout { Layout.fillWidth: true; spacing: 7
                Txt { objectName: "analysis-empty-title"; Layout.fillWidth: true; size: 20; strong: true
                    text: view.stateText || (!view.readable ? "Доступ к анализу выключен" : "Узнайте, что занимает место") }
                Txt { Layout.fillWidth: true; size: 14; color: Theme.muted
                    text: view.active ? view.stateDetail : view.unavailableText }
            }
        }
        Txt { visible: view.working && !!view.result.progress; Layout.fillWidth: true; color: Theme.muted
            text: "Проверено файлов: " + view.number(view.result.progress?.files) + " · каталогов: " + view.number(view.result.progress?.directories_done) }
    }
    Card {
        id: analysis; objectName: "analysis-results"
        visible: !!view.summary; Layout.fillWidth: true; pad: 0; spacing: 0
        GridLayout {
            Layout.fillWidth: true; Layout.margins: view.width < 600 ? 17 : 22
            columns: view.width > 990 ? 3 : view.width > 590 ? 2 : 1; columnSpacing: 30; rowSpacing: 15
            ColumnLayout { Layout.fillWidth: true; spacing: 4
                Txt { text: view.working ? "Учтено в проверенной части" : "Файлы, учтённые при обходе"; size: 13; color: Theme.muted }
                RowLayout { spacing: 4
                    Txt { objectName: "analysis-amount"; text: view.size(view.summary?.logical_bytes).value; size: 33; strong: true }
                    Txt { text: view.size(view.summary?.logical_bytes).unit; size: 17; color: Theme.muted; Layout.alignment: Qt.AlignBottom; Layout.bottomMargin: 5 }
                }
                Txt { text: view.number(view.summary?.file_count) + " файлов · " + view.number(view.summary?.directory_count) + " каталогов"; size: 12; color: Theme.muted }
            }
            ColumnLayout { Layout.fillWidth: true; spacing: 7
                RowLayout { spacing: 8
                    Glyph { symbol: view.working ? "arrows-clockwise" : view.partial || view.deferred ? "warning" : "check-circle"; color: view.statusInk; Layout.preferredWidth: 18; Layout.preferredHeight: 18
                        RotationAnimator on rotation { running: view.working && Theme.motion(view, true) > 0; from: 0; to: 360; duration: 1100; loops: Animation.Infinite } }
                    Txt { objectName: "analysis-status"; text: view.stateText; size: 14 }
                }
                Txt { Layout.fillWidth: true; text: view.stateDetail; color: Theme.muted; size: 12 }
            }
            ColumnLayout { Layout.fillWidth: true; spacing: 7
                Txt { objectName: "analysis-snapshot-time"; Layout.fillWidth: true; size: 12; color: Theme.muted
                    text: view.result.created_at ? "Обход · " + Theme.observationTime(new Date(view.result.created_at * 1000))
                        + " — " + (view.result.completed_at ? Theme.observationTime(new Date(view.result.completed_at * 1000)) : "идёт") : "Время обхода неизвестно" }
                Txt { objectName: "analysis-history"; Layout.fillWidth: true; size: 12; color: view.result.fresh === false ? Theme.amber : Theme.muted
                    text: (view.result.fresh === false ? "Обнаружены изменения. " : "")
                        + "Доступ к показанным объектам проверен. Итоги обхода могут учитывать файлы, доступ к которым с тех пор закрыт." }
            }
        }
        Rectangle {
            visible: !!view.coverageText; Layout.fillWidth: true; implicitHeight: coverageLabel.implicitHeight + 22
            color: Qt.tint(Theme.surface, Qt.rgba(Theme.amber.r, Theme.amber.g, Theme.amber.b, .06))
            Txt { id: coverageLabel; objectName: "analysis-coverage"; anchors.fill: parent; anchors.margins: 11
                text: view.coverageText; color: Theme.amber; size: 13 }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
        GridLayout {
            Layout.fillWidth: true; Layout.margins: 13; columns: view.width > 800 ? 2 : 1; columnSpacing: 15; rowSpacing: 8
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 5
                Repeater { model: ["Каталоги", "Крупные файлы", "Очистка"]
                    MarvinButton { required property string modelData; required property int index
                        objectName: "analysis-tab-" + index; text: modelData; typeSize: 14; implicitHeight: 35
                        glyph: ["folder", "file-text", "trash"][index]; variant: "ghost"; selected: view.tab === index
                        onClicked: view.changeView(index) }
                }
            }
            Entry { id: search; objectName: "analysis-query"; Layout.fillWidth: true; Layout.maximumWidth: view.width > 850 ? 260 : Infinity
                placeholderText: "Найти по имени"; maximumLength: 128; implicitHeight: 35
                onTextEdited: searchDelay.restart(); onAccepted: { searchDelay.stop(); view.query = text; view.offset = 0; view.revision = 0; view.fetch("read") }
                background: Rectangle { radius: 5; color: Theme.bg; border.color: search.activeFocus ? Theme.blue : Theme.border } }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
        GridLayout {
            id: explorer; Layout.fillWidth: true; columns: view.width > 1050 ? 2 : 1; columnSpacing: 0; rowSpacing: 0
            ColumnLayout {
                id: listing; Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 0
                GridLayout {
                    Layout.fillWidth: true; Layout.margins: 12; columns: listing.width > 740 ? 2 : 1; rowSpacing: 6
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        MarvinButton { objectName: "analysis-up"; glyph: "caret-left"; hint: "На уровень выше"; variant: "ghost"; implicitWidth: 32; implicitHeight: 30
                            enabled: view.directory !== "." && !view.ticket; onClicked: view.up() }
                        Flickable {
                            Layout.fillWidth: true; implicitHeight: 32; contentHeight: 32; contentWidth: breadcrumb.implicitWidth
                            clip: true; flickableDirection: Flickable.HorizontalFlick; boundsBehavior: Flickable.StopAtBounds
                            RowLayout { id: breadcrumb; height: 32; spacing: 3
                                Repeater { model: view.crumbs
                                    RowLayout { required property var modelData; required property int index; spacing: 3
                                        Glyph { visible: index > 0; symbol: "caret-right"; color: Theme.muted; Layout.preferredWidth: 12; Layout.preferredHeight: 12 }
                                        Button { id: crumb; objectName: "analysis-crumb-" + parent.index; text: parent.modelData.name
                                            property string path: parent.modelData.path
                                            implicitWidth: Math.min(280, label.implicitWidth + 14); implicitHeight: 30; horizontalPadding: 7; hoverEnabled: true
                                            contentItem: Txt { id: label; text: crumb.text; size: 13; strong: crumb.path === view.directory; color: crumb.hovered || crumb.visualFocus ? Theme.blue : Theme.text; wrapMode: Text.NoWrap; elide: Text.ElideMiddle }
                                            background: Rectangle { color: crumb.hovered || crumb.visualFocus ? Theme.hover : "transparent"; radius: 4 }
                                            ToolTip.visible: hovered; ToolTip.text: view.absolute(path); ToolTip.delay: 600
                                            onClicked: view.openDirectory(path) }
                                    }
                                }
                            }
                        }
                    }
                    RowLayout { visible: view.tab === 0; spacing: 3
                        MarvinButton { objectName: "analysis-mode-contents"; text: "Содержимое"; variant: "ghost"; typeSize: 12; implicitHeight: 30; selected: !view.largestDirectories
                            onClicked: { view.largestDirectories = false; view.offset = 0; view.revision = 0; view.fetch("read") } }
                        MarvinButton { objectName: "analysis-mode-largest"; text: "Крупнейшие"; variant: "ghost"; typeSize: 12; implicitHeight: 30; selected: view.largestDirectories
                            hint: "Крупнейшие каталоги во всей текущей области, включая вложенные"
                            onClicked: { view.largestDirectories = true; view.offset = 0; view.revision = 0; view.fetch("read") } }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: 35; color: Qt.darker(Theme.surface, 1.12)
                    RowLayout { anchors.fill: parent; anchors.leftMargin: 18; anchors.rightMargin: 16; spacing: 16
                        Txt { Layout.fillWidth: true; text: "Имя"; size: 12; color: Theme.muted }
                        Txt { Layout.preferredWidth: listing.width < 650 ? 95 : 120; horizontalAlignment: Text.AlignRight; text: "Размер ↓"; size: 12; strong: true }
                        Txt { visible: listing.width >= 650; Layout.preferredWidth: Math.min(240, listing.width * .22); text: "Доля"; size: 12; color: Theme.muted
                            HoverHandler { id: shareHover }
                            ToolTip.visible: shareHover.hovered; ToolTip.text: "Доля от учтённого объёма текущей области. В рейтинге вложенные каталоги могут входить друг в друга." }
                        Txt { visible: listing.width >= 850; Layout.preferredWidth: 95; horizontalAlignment: Text.AlignRight; text: "Файлов"; size: 12; color: Theme.muted }
                    }
                }
                ListView {
                    id: table; objectName: "analysis-table"; Layout.fillWidth: true
                    Layout.preferredHeight: view.rows.length ? Math.min(530, view.rows.length * 49) : 110
                    model: view.rows; clip: true; reuseItems: true; boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: MarvinScrollBar {}
                    currentIndex: Math.max(0, view.rows.findIndex(r => r.path === view.selectedPath))
                    Keys.onReturnPressed: if (view.selectedRow?.directory) view.openDirectory(view.selectedRow.path)
                    Keys.onEnterPressed: if (view.selectedRow?.directory) view.openDirectory(view.selectedRow.path)
                    Keys.onPressed: event => { if (event.key === Qt.Key_Backspace) { view.up(); event.accepted = true } }
                    onCurrentIndexChanged: if (activeFocus && currentIndex >= 0 && currentIndex < view.rows.length) view.selectedPath = view.rows[currentIndex].path
                    delegate: ItemDelegate {
                        id: row; required property var modelData; required property int index
                        objectName: "analysis-row-" + index; width: table.width; height: 49; hoverEnabled: true
                        highlighted: view.selectedPath === modelData.path
                        Accessible.name: view.name(modelData.path) + ", " + view.bytes(modelData.logical_bytes) + (modelData.directory ? ", каталог" : ", файл")
                        background: Rectangle { color: row.highlighted ? Theme.selected : row.hovered ? Theme.hover : Theme.surface
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Qt.darker(Theme.border, 1.25) }
                            Rectangle { visible: row.visualFocus; anchors.fill: parent; color: "transparent"; border.color: Theme.blue } }
                        contentItem: RowLayout {
                            spacing: 16
                            RowLayout { Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 9
                                Glyph { symbol: row.modelData.directory ? "folder" : "file-text"; color: row.modelData.directory ? Theme.amber : Theme.muted; Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
                                ColumnLayout { Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 2
                                    Txt { Layout.fillWidth: true; text: view.name(row.modelData.path); size: 13; wrapMode: Text.NoWrap; elide: Text.ElideMiddle }
                                    Txt { visible: view.tab !== 0 || view.largestDirectories; Layout.fillWidth: true; size: 11; color: Theme.muted; wrapMode: Text.NoWrap; elide: Text.ElideMiddle
                                        text: row.modelData.path.includes("\\") ? row.modelData.path.slice(0, row.modelData.path.lastIndexOf("\\")) : view.folder }
                                }
                                Glyph { visible: row.modelData.directory; symbol: "caret-right"; color: Theme.muted; Layout.preferredWidth: 12; Layout.preferredHeight: 12 }
                            }
                            Txt { Layout.preferredWidth: listing.width < 650 ? 95 : 120; horizontalAlignment: Text.AlignRight; text: view.bytes(row.modelData.logical_bytes); size: 13; strong: true; wrapMode: Text.NoWrap }
                            RowLayout { visible: listing.width >= 650; Layout.fillWidth: false; Layout.preferredWidth: Math.min(240, listing.width * .22); spacing: 12
                                Bar { Layout.fillWidth: true; implicitHeight: 4; value: Math.min(100, view.share(row.modelData) || 0); ink: Theme.blue }
                                Txt { Layout.preferredWidth: 48; text: view.percent(row.modelData); size: 11; color: Theme.muted; horizontalAlignment: Text.AlignRight }
                            }
                            Txt { visible: listing.width >= 850; Layout.preferredWidth: 95; horizontalAlignment: Text.AlignRight; text: view.number(row.modelData.file_count); size: 12; color: Theme.muted }
                        }
                        leftPadding: 18; rightPadding: 16
                        onClicked: { view.selectedPath = modelData.path; table.currentIndex = index; table.forceActiveFocus() }
                        onDoubleClicked: if (modelData.directory) view.openDirectory(modelData.path)
                        ToolTip.visible: hovered && view.width < 850; ToolTip.delay: 700; ToolTip.text: view.absolute(modelData.path)
                    }
                    Txt { anchors.centerIn: parent; width: parent.width - 36; visible: !view.rows.length; color: Theme.muted; horizontalAlignment: Text.AlignHCenter
                        text: view.query ? "По этому имени ничего не найдено." : view.tab === 2 ? "Подходящих кандидатов в проверенной части нет." : view.working ? "Проверяем выбранную область." : "В этой области нет доступных записей." }
                }
                RowLayout {
                    Layout.fillWidth: true; Layout.margins: 13; spacing: 10
                    Txt { Layout.fillWidth: true; text: view.result.total_matches != null ? "Записей: " + view.number(view.result.total_matches) : "Количество уточняется"; color: Theme.muted; size: 12 }
                    MarvinButton { objectName: "analysis-prev"; glyph: "caret-left"; hint: "Предыдущая страница"; implicitHeight: 31; enabled: view.offset > 0 && !view.ticket
                        onClicked: { view.offset = Math.max(0, view.offset - 50); view.fetch("read") } }
                    MarvinButton { objectName: "analysis-next"; glyph: "caret-right"; hint: "Следующая страница"; implicitHeight: 31; enabled: view.result.next_offset != null && !view.ticket
                        onClicked: { view.offset = view.result.next_offset; view.fetch("read") } }
                }
            }
            Rectangle {
                id: detail; visible: !!view.selectedRow; Layout.fillWidth: explorer.columns === 1
                Layout.preferredWidth: explorer.columns === 2 ? 285 : -1; Layout.minimumWidth: explorer.columns === 2 ? 285 : 0
                Layout.fillHeight: true; implicitHeight: details.implicitHeight + 38; color: Qt.darker(Theme.surface, 1.05)
                Rectangle { width: explorer.columns === 2 ? 1 : parent.width; height: explorer.columns === 2 ? parent.height : 1; color: Theme.border }
                ColumnLayout { id: details; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 19; spacing: 11
                    RowLayout { Layout.fillWidth: true; spacing: 9
                        Glyph { symbol: view.selectedRow?.directory ? "folder" : "file-text"; color: Theme.amber; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                        Txt { objectName: "analysis-detail-name"; Layout.fillWidth: true; text: view.selectedRow ? view.name(view.selectedRow.path) : ""; size: 17; strong: true; wrapMode: Text.WrapAnywhere }
                    }
                    Txt { Layout.fillWidth: true; text: view.selectedRow ? view.absolute(view.selectedRow.path) : ""; color: Theme.muted; size: 11; wrapMode: Text.WrapAnywhere }
                    Txt { text: view.bytes(view.selectedRow?.logical_bytes); size: 27; strong: true }
                    Txt { Layout.fillWidth: true; text: view.selectedRow ? view.percent(view.selectedRow) + " от учтённого объёма области" : ""; size: 11; color: Theme.muted }
                    ColumnLayout { Layout.fillWidth: true; spacing: 7
                        Repeater { model: [
                            {label: "На диске", value: view.bytes(view.selectedRow?.allocated_bytes)},
                            {label: "Файлов", value: view.number(view.selectedRow?.file_count)},
                            {label: "Каталогов", value: view.selectedRow?.directory ? view.number(view.selectedRow.directory_count) : "—"},
                            {label: "Покрытие", value: view.selectedRow?.partial || !view.selectedRow?.complete ? "Учтена часть" : "Проверено"}]
                            RowLayout { required property var modelData; Layout.fillWidth: true
                                Txt { Layout.fillWidth: true; text: modelData.label; size: 12; color: Theme.muted }
                                Txt { text: modelData.value; size: 12 }
                            }
                        }
                    }
                    MarvinButton { objectName: "analysis-open-selected"; visible: !!view.selectedRow?.directory; Layout.fillWidth: true; text: "Открыть каталог"; glyph: "folder-open"; typeSize: 13
                        enabled: !view.ticket; onClicked: view.openDirectory(view.selectedRow.path) }
                    MarvinButton { objectName: "analysis-cleanup-selected"; visible: !view.elevated && !!view.selectedRow?.temporary_candidate; Layout.fillWidth: true; text: "Проверить для очистки"; glyph: "shield-check"; typeSize: 13
                        enabled: view.canChange && !view.actionTicket && view.result.state === "completed"; onClicked: view.prepareCandidate() }
                    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border; Layout.topMargin: 4 }
                    Txt { Layout.fillWidth: true; text: "По категориям · текущая область"; size: 12 }
                    Row { id: segments; Layout.fillWidth: true; Layout.preferredHeight: 6
                        Repeater { model: view.categories
                            Rectangle { required property var modelData; width: segments.width * modelData.bytes / Math.max(1, view.summary?.logical_bytes || 0); height: 6; color: modelData.ink }
                        }
                    }
                    Repeater { model: view.categories
                        RowLayout { required property var modelData; Layout.fillWidth: true; spacing: 6
                            Rectangle { Layout.preferredWidth: 4; Layout.preferredHeight: 4; radius: 2; color: modelData.ink }
                            Txt { Layout.fillWidth: true; text: modelData.label; size: 11; color: Theme.muted }
                            Txt { text: view.bytes(modelData.bytes); size: 11 }
                        }
                    }
                }
            }
        }
    }
    Txt { visible: !!view.summary; Layout.fillWidth: true; color: Theme.muted; size: 12
        text: view.tab === 2 ? "Кандидат — рекомендация. Перед удалением Marvin заново проверит файл и запросит подтверждение."
            : "Размеры относятся к моменту проверки. Несколько имён одного файла учитываются отдельно. После изменений запустите анализ снова." }
    Txt { visible: !!view.pageNotice || !!view.actionError; Layout.fillWidth: true; size: 13; color: Theme.amber; text: view.actionError || view.pageNotice }
    FileActions { visible: view.readable && !!view.selection; Layout.fillWidth: true
        folder: view.folder; scopeId: view.selection; scan: view.result.state === "completed" ? view.requestId : "" }
}
