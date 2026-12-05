pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Card {
    id: view
    objectName: "fileIndexAnalytics"
    required property string selection
    property string ticket: ""
    property var result: ({})
    property int range: 24
    readonly property bool paused: !!result.paused
    readonly property string phase: ({
        waiting: "Ожидание построения", indexing: "Идёт индексация", ready: "Индекс готов",
        partial: "Неполный индекс", paused: result.reason === "manual_cancel" ? "Построение остановлено" : "На паузе",
        unavailable: "Область недоступна", error: "Ошибка индекса"
    })[result.state] || (result.error ? "Ошибка чтения" : "Чтение индекса")
    readonly property string stageText: ({
        attach: "Проверка области", enumerate: "Перечисление файлов", reconcile: "Сверка каталогов",
        journal: "Чтение изменений", prune: "Обновление удалённых записей", command: "Применение команды",
        open_index: "Открытие базы", idle: "", mft: "Перечисление MFT", enrichment: "Чтение метаданных"
    })[result.stage] || ""
    readonly property var reasons: ({
        history_visibility_unverified: "Часть истории скрыта, поскольку доступ к исходным файлам этих наблюдений не подтверждён.",
        aggregate_visibility_unverified: "Сохранённые итоги и история области скрыты, пока не подтверждён доступ к файлам, из которых они рассчитаны.",
        ranking_changed: "Некоторые записи изменились или стали недоступны. Общий размер области сейчас неизвестен.",
        ordinary_token_required: "Запустите Marvin без повышения прав, чтобы использовать файловый индекс.",
        access_denied: "Windows отказала в доступе к области.",
        stale_volume: "По выбранному пути подключён другой том или каталог.",
        volume_offline: "Том или выбранный каталог недоступен.",
        sqlite_busy: "База индекса занята.",
        sqlite_full: "SQLite не хватает места для записи индекса.",
        sqlite_error: "SQLite сообщила об ошибке при работе с индексом.",
        journal_gap: "Часть изменений уже отсутствует в журнале. Выполняется полная сверка.",
        journal_changed: "Журнал тома сменился. Выполняется полная сверка.",
        watch_gap: "Часть уведомлений пропущена. Выполняется полная сверка.",
        filesystem_error: "Не удалось прочитать метаданные файловой системы.",
        index_worker_error: "Операция индексатора завершилась ошибкой.",
        file_index_unreadable: "Не удалось открыть базу индекса.",
        incompatible_file_index: "Версия базы индекса несовместима с этой сборкой.",
        source_unavailable: "Служба индекса недоступна.",
        permission_denied: "Разрешение на чтение файловых метаданных отозвано."
    })
    readonly property string issueText: {
        const reason = result.error || result.reason
        let message = reasons[reason] || (result.error ? Theme.error(result.error) : "")
        if (result.system_code != null) message += " Код " + result.system_code + "."
        if (result.retry_at != null)
            message += " Следующая попытка · " + Theme.observationTime(new Date(result.retry_at * 1000))
        return message
    }
    function bytes(n) {
        if(typeof n!=="number") return "Нет данных"
        let unit=0, size=n
        while(Math.abs(size)>=1024 && unit<4){ size/=1024; ++unit }
        return size.toLocaleString(Qt.locale("ru_RU"),"f",unit?1:0)+" "+["Б","КиБ","МиБ","ГиБ","ТиБ"][unit]
    }
    function fetch(action) {
        if (selection) ticket=panel.inspectPage("file_index",{scope_id:selection,action:action,hours:range})
    }
    onSelectionChanged:{ ticket=""; result=({}); Qt.callLater(fetch,"read") }
    Component.onCompleted: Qt.callLater(fetch,"read")
    Connections { target:panel; function onInspectionReady(id,data){ if(id===view.ticket){ view.ticket="";view.result=data } } }
    Timer {
        interval: view.complete ? 5000 : 1200
        repeat: true
        running: view.visible && !!view.selection && view.Window.window?.visible === true
            && view.Window.window.visibility !== Window.Minimized
        onTriggered:if(!view.ticket)view.fetch("read") }
    readonly property var categories: detailed ? result.categories || [] : []
    readonly property real logicalBytes: result.logical_bytes ?? 0
    readonly property var volumeSpace: result.volume_space || null
    readonly property bool complete: result.state === "ready"
    readonly property bool working: result.state === "indexing"
    readonly property bool hasAnalytics: ["ready", "partial"].includes(result.state)
    readonly property bool limited: result.reason === "aggregate_visibility_unverified"
    readonly property bool hasTotals: !limited && (hasAnalytics || working || paused)
        && result.reason !== "ranking_changed" && result.logical_bytes != null
    readonly property var sample: (working || result.state === "partial" || limited)
        && result.preliminary?.coverage === "verified_sample" ? result.preliminary : null
    readonly property var ordinary: result.ordinary || null
    readonly property var liveFolders: ["waiting", "indexing", "partial", "ready"].includes(result.state)
        ? (result.live_folders || []).map(r => ({path:r.path, bytes:r.logical_bytes, file_count:r.file_count, coverage:r.coverage})) : []
    readonly property string modeText: !ordinary ? "" : ordinary.origin === "cached" ? "Использован готовый индекс"
        : ordinary.mode === "requested" ? "Приоритет анализа выбранной области"
        : ordinary.mode_reason === "fullscreen_direct3d" ? "Тихий фон · полноэкранное приложение Direct3D"
        : ordinary.mode === "game" ? "Тихий фон для игр" : "Фоновая индексация"
    readonly property var timings: !ordinary ? [] : [
        {label: "До первого рейтинга каталогов", value: ordinary.first_ranking_seconds},
        {label: "До завершения обхода", value: ordinary.traversal_seconds},
        {label: "До сохранения и сверки индекса", value: ordinary.durable_seconds},
        {label: "Прошло с начала замера", value: ordinary.elapsed_seconds},
        {label: "Чтение отчёта", value: ordinary.last_report_seconds}
    ].filter(row => typeof row.value === "number")
    readonly property bool sampleOnly: !!sample && !hasTotals
    readonly property bool sampleRanks: !!sample && !(hasAnalytics && hasTotals)
    readonly property bool detailed: hasAnalytics && hasTotals
    readonly property var moreVerifiedFiles: {
        if (!sampleRanks || !hasAnalytics) return []
        const shown = new Set(sample.files.map(row => row.path))
        return (result.files || []).filter(row => !shown.has(row.path))
    }
    readonly property var rankedFiles: {
        if (!sampleRanks) return hasAnalytics ? result.files || [] : []
        if (!moreVerifiedFiles.length) return sample.files
        return sample.files.concat(moreVerifiedFiles).sort((a, b) => b.bytes - a.bytes || a.path.localeCompare(b.path))
    }
    readonly property var rankedFolders: sampleRanks ? sample.folders : (detailed ? result.folders || [] : [])
    readonly property var verifiedFolders: (limited || ["waiting", "indexing", "partial"].includes(result.state)) ? result.verified_folders || [] : []
    readonly property string coverageText: {
        if (complete && hasTotals) return "Полная сверка доступной области"
        if (sampleOnly) return "Предварительный отчёт по проверенной выборке"
        if (hasTotals) return "Предварительный отчёт по учтённой части области"
        if (limited) return "Доступны только результаты с подтверждённым доступом"
        return "Объём файлов области пока недоступен"
    }
    readonly property var categoryPalette: ({
        "Изображения": ["camera", Theme.moduleStyles.desktop.ink],
        "Видео": ["play", Theme.moduleStyles.system.ink],
        "Аудио": ["pulse", Theme.green],
        "Архивы": ["archive", Theme.amber],
        "Документы": ["file-text", Theme.blue],
        "Временные файлы": ["timer", Theme.danger],
        "Приложения": ["package", "#80d5c5"],
        "Прочее": ["stack", Theme.muted]
    })
    function categoryStyle(name) { return categoryPalette[name] || categoryPalette["Прочее"] }
    function number(value) { return value.toLocaleString(Qt.locale("ru_RU"), "f", 0) }
    function rate(value) {
        if (value == null) return "Идёт замер скорости"
        const reading = value > 0 && value < 0.1 ? "< 0,1"
            : value.toLocaleString(Qt.locale("ru_RU"), "f", value < 10 && value % 1 ? 1 : 0)
        return "Скорость · " + reading + " зап./с"
    }
    spacing: 14

    GridLayout {
        Layout.fillWidth: true
        columns: width < 360 ? 1 : 2
        SectionTitle { Layout.fillWidth: true; title: "Файловый индекс"; glyph: "database"; titleSize: 21 }
        Badge { objectName: "indexPhase"; text: view.phase; ink: view.result.error ? Theme.danger : view.complete ? Theme.green : Theme.amber }
    }
    ColumnLayout {
        visible: !!view.volumeSpace; Layout.fillWidth: true; spacing: 5
        Txt { objectName: "indexVolumeLine"; Layout.fillWidth: true; size: 15; strong: true
            text: view.volumeSpace ? "Том Windows · занято " + view.bytes(view.volumeSpace.used)
                + " из " + view.bytes(view.volumeSpace.total) + " · свободно " + view.bytes(view.volumeSpace.free) : "" }
        Bar { visible: view.volumeSpace?.total > 0; Layout.fillWidth: true; implicitHeight: 3; ink: Theme.blue
            value: view.volumeSpace?.total ? 100 * view.volumeSpace.used / view.volumeSpace.total : 0 }
    }
    RowLayout {
        visible: view.result.updated != null
        Layout.fillWidth: true; spacing: 6
        Glyph { symbol: "clock"; color: Theme.muted; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
        Txt { Layout.fillWidth: true; size: 13; color: Theme.muted
            text: view.result.updated != null ? "Последняя успешная сверка · " + Theme.observationTime(new Date(view.result.updated*1000)) : "" }
    }
    RowLayout {
        visible: view.working || (!!view.stageText && !!view.result.error)
        Layout.fillWidth: true
        BusyIndicator { running: view.working && visible && view.Window.window?.visible === true
            visible: view.working; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 3
            Txt { Layout.fillWidth: true; color: Theme.amber; size: 14
                objectName: "indexProgress"
                text: [view.stageText || "Индексация",
                       view.result.processed != null ? "обработано записей: " + view.number(view.result.processed) : ""
                      ].filter(Boolean).join(" · ") }
            Txt { objectName: "indexRate"; Layout.fillWidth: true; strong: true; size: 14
                visible: view.working; text: view.rate(view.result.entries_per_second) }
            Txt { objectName: "indexQueue"; Layout.fillWidth: true; size: 13; color: Theme.muted
                visible: view.working && !!view.result.work
                text: view.result.work ? "Каталогов в очереди: "
                    + view.number(view.result.work.pending_deep + view.result.work.pending_shallow)
                    + " · сверка прежних записей: " + view.number(view.result.work.sweeps_pending) : "" }
        }
    }
    Txt { Layout.fillWidth: true; visible: !!view.result.rebuilt_after_damage; color: Theme.amber
        text: "Повреждённая копия сохранена. System восстанавливает индекс." }
    Ranking { objectName: "indexLiveFolders"; visible: entries.length > 0
        heading: "Крупные каталоги области"; symbol: "folder-open"; accent: Theme.amber; entries: view.liveFolders
        description: "Каталоги верхнего уровня по учтённому логическому объёму." }
    Txt { objectName: "indexCoverage"; Layout.fillWidth: true; strong: true
        text: view.coverageText; color: view.complete && view.hasTotals ? Theme.green : Theme.muted }
    GridLayout {
        visible: view.hasTotals || view.sampleOnly
        Layout.fillWidth: true; columns: width < 505 ? 1 : view.sampleOnly ? 2 : 3
        columnSpacing: 8; rowSpacing: 6; uniformCellWidths: true
        SummaryCard { objectName: "indexAreaSize"; Layout.fillWidth: true; Layout.fillHeight: true
            glyph: "hard-drives"; ink: Theme.blue
            title: view.sampleOnly ? "Объём выборки" : view.complete ? "Размер области" : "Учтённый объём"
            value: view.bytes(view.sampleOnly ? view.sample.logical_bytes : view.result.logical_bytes) }
        SummaryCard { objectName: "indexFiles"; Layout.fillWidth: true; Layout.fillHeight: true
            glyph: "file-text"; ink: Theme.green
            title: view.sampleOnly ? "Проверено файлов" : "Файлов"
            value: view.sampleOnly ? view.number(view.sample.verified_files)
                : view.result.file_count != null ? view.number(view.result.file_count) : "—" }
        SummaryCard { objectName: "indexFolders"; Layout.fillWidth: true; Layout.fillHeight: true
            visible: !view.sampleOnly
            glyph: "folder"; ink: Theme.amber; title: "Каталогов"
            value: view.result.directory_count != null ? view.number(view.result.directory_count) : "—" }
    }

    SectionTitle { visible: view.detailed; Layout.fillWidth: true; title: "По категориям"; glyph: "squares-four" }
    Row {
        id: segments
        visible: view.detailed && view.logicalBytes > 0
        Layout.fillWidth: true; Layout.preferredHeight: 10
        Repeater {
            model: view.categories
            Rectangle {
                required property var modelData
                width: segments.width * modelData.bytes / Math.max(1, view.logicalBytes)
                height: 10; color: view.categoryStyle(modelData.category)[1]
            }
        }
    }
    GridLayout {
        visible: view.detailed
        Layout.fillWidth: true; columns: width < 520 ? 1 : width < 900 ? 2 : 3
        columnSpacing: 22; rowSpacing: 7; uniformCellWidths: true
        Repeater {
            model: view.categories
            RowLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 7
                Glyph { symbol: view.categoryStyle(modelData.category)[0]; color: view.categoryStyle(modelData.category)[1]
                    Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
                Txt { Layout.fillWidth: true; text: modelData.category; size: 14 }
                Txt { text: view.bytes(modelData.bytes); strong: true; size: 14 }
            }
        }
    }
    Txt { visible: view.detailed && view.result.file_count === 0; Layout.fillWidth: true
        color: Theme.muted; text: "В доступной части области файлов пока нет." }

    component Ranking: ColumnLayout {
        id: ranking
        required property string heading
        required property string symbol
        required property color accent
        required property var entries
        property string description: ""
        property bool groupRootFiles: false
        property bool expanded: false
        Connections { target: view; function onSelectionChanged() { ranking.expanded = false } }
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 9
        SectionTitle { Layout.fillWidth: true; title: ranking.heading; glyph: ranking.symbol; ink: ranking.accent; titleSize: 17 }
        Txt { visible: !!ranking.description; Layout.fillWidth: true; size: 13; color: Theme.muted; text: ranking.description }
        Repeater {
            model: ranking.expanded ? ranking.entries : ranking.entries.slice(0,6)
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 3
                RowLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 1
                        objectName: ranking.objectName + "Name"
                        text: ranking.groupRootFiles && modelData.path === "." ? "Файлы в корне" : modelData.path
                        size: 14; maximumLineCount: 1; wrapMode: Text.NoWrap; elide: Text.ElideMiddle
                        HoverHandler { id: hover }
                        ToolTip.visible: hover.hovered && truncated; ToolTip.text: text; ToolTip.delay: 450 }
                    Txt { objectName: ranking.objectName + "Size"; size: 13; strong: true
                        text: (modelData.file_count != null ? "Файлов: " + view.number(modelData.file_count) + " · " : "")
                            + view.bytes(modelData.bytes) }
                }
                Txt { objectName: ranking.objectName + "Coverage"; visible: !!modelData.coverage
                    size: 13; color: Theme.muted; text: modelData.coverage === "complete" ? "Проверено целиком" : "Учтена часть файлов" }
                Bar { Layout.fillWidth: true; implicitHeight: 3; ink: ranking.accent
                    value: 100 * modelData.bytes / Math.max(1, ranking.entries[0].bytes) }
            }
        }
        Txt { visible: !ranking.entries.length; text: "Нет данных для сравнения"; size: 13; color: Theme.muted }
        MarvinButton { objectName: ranking.objectName + "More"; visible: ranking.entries.length > 6
            variant: "link"; text: ranking.expanded ? "Свернуть список" : "Ещё " + (ranking.entries.length - 6)
            glyph: ranking.expanded ? "caret-down" : "caret-right"; onClicked: ranking.expanded = !ranking.expanded }
    }
    Txt { objectName: "indexSampleCoverage"; visible: view.sampleRanks; Layout.fillWidth: true
        size: 14; color: Theme.muted
        text: !view.sampleRanks ? "" : (view.sampleOnly ? "" : "Проверено файлов: " + view.number(view.sample.verified_files)
                + " (" + view.bytes(view.sample.logical_bytes) + "). ")
            + "В разделе «Каталоги выборки» учтены только файлы выборки."
            + (view.moreVerifiedFiles.length ? " Список файлов дополнен проверенными записями индекса." : "") }
    GridLayout {
        visible: view.detailed || view.rankedFiles.length > 0 || view.rankedFolders.length > 0 || view.verifiedFolders.length > 0
        Layout.fillWidth: true; columns: width < 600 ? 1 : 2
        uniformCellWidths: true; columnSpacing: 24; rowSpacing: 12
        Ranking { objectName: "indexVerifiedFolders"; visible: entries.length > 0
            heading: "Проверенные каталоги"; description: "Полный логический размер файлов в каждой из этих папок."
            symbol: "folder-open"; accent: Theme.green; entries: view.verifiedFolders }
        Ranking { objectName: "indexFolderRanking"; visible: view.detailed || entries.length > 0
            heading: view.sampleRanks ? "Каталоги выборки" : view.complete ? "Крупнейшие каталоги" : "Крупные учтённые каталоги"
            groupRootFiles: view.sampleRanks
            symbol: "folder-open"; accent: Theme.amber; entries: view.rankedFolders }
        Ranking { objectName: "indexFileRanking"; visible: view.detailed || entries.length > 0
            heading: view.complete && view.hasTotals ? "Крупнейшие файлы" : "Крупные проверенные файлы"
            symbol: "file-text"; accent: Theme.blue; entries: view.rankedFiles }
    }
    Notice {
        objectName: "indexDiagnosis"
        visible: !!view.issueText || !!view.result.skipped || !!view.result.withheld_paths
        Layout.fillWidth: true; warning: true
        message: [view.issueText,
                  view.result.skipped ? "Недоступных каталогов: " + view.number(view.result.skipped) : "",
                  view.result.withheld_paths ? "Строк исключено из рейтингов после проверки доступа: " + view.number(view.result.withheld_paths) : ""
                 ].filter(Boolean).join("  ")
    }
    Txt { objectName: "indexMode"; visible: !!view.ordinary; Layout.fillWidth: true; size: 14; color: Theme.muted
        text: view.modeText }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
        MarvinButton { objectName: "indexAnalyze"; text: "Анализировать сейчас"; glyph: "hard-drives"
            visible: !!view.ordinary && !view.paused
            enabled: !!view.selection && !view.ticket && view.ordinary?.mode !== "requested"
            hint: "Повысить приоритет обычного обхода выбранной области до завершения анализа"
            onClicked: view.fetch("analyze") }
        MarvinButton { text: "Сверить индекс"; glyph: "arrows-clockwise"; enabled: !!view.selection && !view.ticket && !view.paused && !view.working; onClicked: view.fetch("reconcile")
            hint: "Проверить изменения в выбранной области" }
        MarvinButton { objectName: "indexPause"; text: view.paused ? "Продолжить" : "Пауза"; enabled: !!view.selection && !view.ticket; onClicked: view.fetch(view.paused ? "resume" : "pause") }
        MarvinButton { visible: view.working; enabled: !view.ticket; text: "Отменить"; onClicked: view.fetch("cancel") }
    }
    Disclosure {
        objectName: "indexDetails"; Layout.fillWidth: true; title: "Сведения об индексе"
        Txt { objectName: "indexChangeSource"; Layout.fillWidth: true; color: Theme.muted
            text: ({"usn":"NTFS · журнал изменений","directory_changes":"Уведомления Windows · сверка после перезапуска","reconcile":"Периодическая сверка каталогов"})[view.result.mechanism] || "Источник уточняется" }
        Txt { objectName: "indexOrdinaryCounts"; Layout.fillWidth: true; color: Theme.muted
            visible: view.ordinary?.enumerated != null && view.ordinary?.committed != null
            text: visible ? "Имена за время замера · прочитано " + view.number(view.ordinary.enumerated)
                + " · сохранено " + view.number(view.ordinary.committed) : "" }
        MarvinButton { objectName: "indexGamePolicy"; visible: !!view.ordinary
            text: view.ordinary?.background_mode === "game" ? "Тихий фон для игр включён" : "Включить тихий фон для игр"
            selected: view.ordinary?.background_mode === "game"; enabled: !!view.selection && !view.ticket
            hint: "Ограничить фоновые чтения для всех областей. Явный анализ получает повышенный приоритет."
            onClicked: view.fetch(selected ? "background" : "game") }
        Txt { visible: ["background", "requested"].includes(view.ordinary?.origin); Layout.fillWidth: true; strong: true; size: 14
            text: view.ordinary?.origin === "requested" ? "Замер запрошенного анализа" : "Замер фонового обхода" }
        Repeater {
            model: view.timings
            Pair { required property var modelData; objectName: "indexTime-" + index
                required property int index
                Layout.fillWidth: true; label: modelData.label
                value: modelData.value > 0 && modelData.value < 0.01 ? "< 0,01 с"
                    : modelData.value.toLocaleString(Qt.locale("ru_RU"), "f", 2) + " с" }
        }
        Txt { visible: !!view.result.physical; Layout.fillWidth: true; color: Theme.muted
            text: "Выделено на диске: "+view.bytes(view.result.physical?.bytes) +
                (view.result.physical?.unknown ? " · без измерения для "+view.result.physical.unknown+" файлов" : "") }
        Txt { Layout.fillWidth: true; size: 13; color: Theme.muted
            text: "Размер области суммирует логические размеры файлов. Защищённые каталоги и точки повторной обработки исключены." }
    }
    Disclosure {
        visible: view.detailed || (view.hasAnalytics && !!view.result.temporary_files?.length); Layout.fillWidth: true; title: "Временные файлы"
        id: temporary
        readonly property var summary: (view.result.categories || []).find(c => c.category === "Временные файлы")
        Txt { Layout.fillWidth:true; color:Theme.muted
            text: temporary.summary ? temporary.summary.count+" файлов · "+view.bytes(temporary.summary.bytes)
                : view.result.temporary_files?.length ? "Файлы с подтверждённым доступом" : "В доступной части индекса подходящих файлов пока нет" }
        Repeater { model: view.result.temporary_files || []
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:view.bytes(modelData.bytes) } }
        Txt { Layout.fillWidth:true; color:Theme.muted; size:13
            text: "Учитываются поддерживаемые временные файлы и дампы старше семи суток. Очистка требует отдельного плана." }
    }
    Disclosure {
        visible: view.detailed; Layout.fillWidth:true; title:"Динамика занятого места"
        Choice { model:["24 часа","7 дней","30 дней"]; onActivated:index=>{view.range=[24,168,720][index];view.fetch("read")} }
        Repeater { model:(view.result.growth || []).slice(0,6)
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:"+"+view.bytes(modelData.bytes) } }
        Txt { Layout.fillWidth:true; color:Theme.muted; text: {
            const h=view.result.history || []
            const last=view.result.latest
            if(!h.length || !last) return "Для сравнения нужны наблюдения индекса."
            return "Свободное место на томе: "+view.bytes(last.free-h[0].free)+"   ·   Логический объём области: "+view.bytes(last.used-h[0].used)
        }}
        Txt { Layout.fillWidth:true; size:13; color:Theme.muted; text: {
            const growth=view.result.growth || []
            if(!growth.length) return "Рост каталогов за выбранный период не зарегистрирован."
            return "Наибольший наблюдаемый прирост: "+growth[0].path+" (+"+view.bytes(growth[0].bytes)+"). Вложенные каталоги входят в размер родителей."
        }}
    }
}
