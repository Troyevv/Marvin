import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: view
    required property string category
    required property string title
    required property string drive
    required property var scopes
    required property string savedScope
    required property bool running
    signal scopeChosen(string token)
    signal storageRequested()
    readonly property var matching: scopes
    readonly property int selectedScope: {
        const saved = scopes.findIndex(s => s.id === savedScope)
        return saved >= 0 ? saved : Math.max(0, scopes.findIndex(s => s.default))
    }
    readonly property var scope: scopes[selectedScope] || ({})
    readonly property string folder: scope.path || ""
    readonly property string scopeToken: scope.id || ""
    readonly property bool shown: visible && !!Window.window && Window.window.visible && Window.window.visibility !== Window.Minimized
    property var result: ({})
    property string ticket: ""
    property int offset: 0
    property string job: ""
    property string snapshot: ""
    property string query: ""
    property string group: ""
    readonly property bool inventory: category === "hardware"
    readonly property bool extended: ["resources", "processes", "applications"].includes(category)
    readonly property bool files: category === "files"
    readonly property var summary: result.summary || ({})
    readonly property bool pendingJob: ["queued", "running", "cancelling"].includes(result.state)
    function allowed(name) { return panel.grants.some(g => g.name === name && g.enabled) }
    readonly property bool readable: running && allowed("system_inventory")
        && (!["adapters", "connections", "reachability"].includes(category) || allowed("system_network"))
        && (category !== "events" || allowed("system_event_metadata"))
    readonly property bool canStart: readable && allowed("jobs")
    function fetch(action, pulse, paging) {
        if (files || !shown || !readable || !category) return
        let payload = {category: category, action: action, drive: drive, offset: offset, query: query}
        if (category === "events" && eventLevel.currentIndex > 0) payload.events = {level: [0, 2, 1, 3, 4, 5][eventLevel.currentIndex]}
        if (job && action === "read") payload.job = job
        if (snapshot && pulse) payload.known = snapshot
        if (inventory && (paging || (offset > 0 && !pulse)) && result.snapshot && !result.failed_attempt)
            payload.snapshot = result.snapshot.snapshot_id
        ticket = panel.inspectPage("system_inspection", payload)
    }
    Timer { id: readSelection; interval: 0; onTriggered: view.fetch("read") }
    function reset() {
        readSelection.stop(); poll.stop(); searchDelay.stop(); ticket = ""; job = ""; snapshot = ""; offset = 0; result = ({})
        if (shown && readable && !files) readSelection.restart()
    }
    function refresh() { offset = 0; job = ""; snapshot = ""; fetch("collect") }
    function filter(source = "") {
        searchDelay.stop()
        group = source
        if (source) search.text = ""
        offset = 0
        query = source ? "[" + source + "]" : search.text
        fetch("read")
    }
    Timer { id: searchDelay; interval: 150; onTriggered: view.filter() }
    Timer { id: poll; interval: 800; onTriggered: if (!view.ticket) view.fetch("read", true) }
    onCategoryChanged: { group = ""; query = ""; if (search) search.text = ""; reset() }
    onReadableChanged: reset()
    onShownChanged: reset()
    Component.onCompleted: reset()
    Connections {
        target: panel
        function onInspectionPulse() {
            if (view.inventory && view.offset > 0) return
            if (view.shown && view.readable && !view.files && !view.ticket && !view.pendingJob) view.fetch("read", true)
        }
        function onInspectionReady(id, data) {
            if (id !== view.ticket || !view.readable || !view.shown || view.files) return
            view.ticket = ""
            if (data.unchanged) {
                if (data.monitoring !== undefined && (data.monitoring !== view.result.monitoring || data.stale !== view.result.stale))
                    view.result = Object.assign({}, view.result, {monitoring: data.monitoring, stale: data.stale})
                return
            }
            if (view.inventory && data.snapshot && data.snapshot_id === view.snapshot && view.result.stale)
                data.stale = true
            view.result = data
            if (data.job) view.job = data.job
            if (data.snapshot_id) { view.snapshot = data.snapshot_id; view.job = "" }
            if (view.pendingJob) poll.restart()
        }
    }
    spacing: 12
    // Keep this bounded page across System category changes; hidden views do no
    // reads. The runtime owns scan lifetime, including after the panel closes.
    FileAnalysisView {
        visible: view.files; Layout.fillWidth: true
        selection: view.scopeToken; folder: view.folder; scopes: view.scopes; running: view.running
        onScopeChosen: token => view.scopeChosen(token)
        onStorageRequested: view.storageRequested()
    }
    SectionTitle { visible: !view.files; Layout.fillWidth: true; title: view.title
        subtitle: view.result.snapshot?.completed_at ? "Наблюдение · " + Theme.observationTime(view.result.snapshot.completed_at) : "Сохранённые наблюдения Windows" }
    Flow {
        visible: !view.files; Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 8
        MarvinButton { objectName: "collect-" + view.category; text: view.extended ? "Подробная диагностика" : "Обновить"
            glyph: "arrows-clockwise"; enabled: view.canStart && !view.ticket && !view.pendingJob; onClicked: view.refresh() }
        MarvinButton { objectName: "cancel-inspection"; visible: view.pendingJob; text: "Отменить"; enabled: !!view.job && view.result.state !== "cancelling"; onClicked: panel.cancelJob(view.job) }
    }
    Notice {
        Layout.fillWidth: true; visible: !view.files && !!message
        warning: !!view.result.error || !view.readable || !!view.summary.partial
        message: !view.running ? "Подсистема System отключена." : !view.readable ? "В настройках доступа разрешите "
            + (view.category === "events" ? "диагностику и метаданные журнала событий" : ["adapters", "connections", "reachability"].includes(view.category) ? "диагностику и сетевые сведения" : "диагностику оборудования и программ") + "."
            : view.result.error ? Theme.error(view.result.error)
            : view.pendingJob ? Theme.status(view.result.state) + " · источники: " + (view.result.current || 0) + " / " + (view.result.total || "—")
            : view.result.monitoring === false ? "Фоновый сбор этой категории выключен."
            : view.result.failed_attempt ? "Сбор " + Theme.observationTime(view.result.failed_attempt.completed_at) + " завершился ошибкой. Показано последнее доступное наблюдение."
            : view.result.stale ? "Последнее наблюдение устарело. Показаны сохранённые данные."
            : view.result.state === "empty" ? (view.extended ? "" : "Ожидаем первое наблюдение Windows.")
            : view.ticket && !view.snapshot ? "Чтение данных…"
            : view.result.state === "cancelled" ? "Сбор отменён." : view.summary.partial ? "Часть путей исключена: " + Object.entries(view.summary.skipped || {}).map(x => view.reason(x[0]) + " · " + x[1]).join(", ") : ""
    }
    function reason(code) {
        return ({component_missing:"компонент датчиков не установлен",component_incompatible:"версия компонента несовместима",driver_unavailable:"подписанный драйвер недоступен",namespace_missing:"пространство WMI не зарегистрировано",class_missing:"класс WMI не зарегистрирован",access_denied:"отказ Windows",no_sensor:"датчик отсутствует",not_reported:"источник не сообщил значение",unsupported:"источник не поддерживается",source_unavailable:"источник недоступен",timeout:"истекло время",size_limit:"лимит выдачи",invalid_source_data:"некорректные данные",protected:"защищённые пути",entry_unavailable:"файл недоступен",directory_unavailable:"папка недоступна",reparse_point:"точки повторной обработки",different_volume:"другой том"})[code] || code
    }
    function bytes(n) { if(n==null)return "—"; if(n<1024)return n+" Б"; if(n<1048576)return (n/1024).toFixed(1)+" КиБ"; if(n<1073741824)return (n/1048576).toFixed(1)+" МиБ";return (n/1073741824).toFixed(2)+" ГиБ" }
    function measurement(m) {
        const labels={fan_speed:"Скорость вентилятора",voltage:"Напряжение",power:"Мощность",free:"Свободно",capacity:"Ёмкость",working_set:"Рабочая память",temperature:"Температура",clock:"Частота",cores:"Ядра",logical_processors:"Логические процессоры",gpu_load:"Загрузка GPU",cpu_load:"Загрузка CPU",cpu_min_interval_load:"Минимальная загрузка",cpu_sample_duration:"Интервал",ram_total:"Всего ОЗУ",ram_available:"Доступно ОЗУ",vram_total:"Видеопамять",vram_used:"Занято видеопамяти",latency:"Задержка",link_speed:"Скорость",uptime:"Время работы",wear:"Износ",power_on:"Наработка",read_uncorrected:"Ошибки чтения",write_uncorrected:"Ошибки записи",kernel_cpu_time:"Время ядра",user_cpu_time:"Время пользователя"}
        const units={rpm:" об/мин",volts:" В",watts:" Вт",percent:" %",celsius:" °C",seconds:" с",ms:" мс",MHz:" МГц",Mbps:" Мбит/с",hours:" ч",count:""}
        if (m.name === "uptime" && m.unit === "seconds" && m.value != null) {
            const total = Math.floor(m.value)
            const days = Math.floor(total / 86400)
            const clock = [Math.floor(total / 3600) % 24, Math.floor(total / 60) % 60, total % 60]
                .map(n => String(n).padStart(2, "0")).join(":")
            return labels.uptime + " · " + (days ? days + " д " : "") + clock
        }
        return (labels[m.name]||m.name)+" · "+(m.value==null?reason(m.reason): m.unit==="bytes"?bytes(m.value):Number(m.value.toFixed(2))+(units[m.unit]||""))
    }
    function details(r) {
        let role=({user:"Пользовательский том",system:"Том Windows",service:"Служебный раздел",recovery:"Раздел восстановления",unknown:"Назначение не установлено"})[r.volume_role]
        let values=[r.kind==="volume"?role:null,r.publisher,r.version,r.manufacturer,r.filesystem,r.health,r.state,r.start_mode,r.local_address,r.remote_address]
        if(r.pid!=null)values.push("PID "+r.pid)
        if(r.created_at)values.push("Запуск "+Theme.observationTime(r.created_at))
        if(r.event_id!=null)values.push("Событие "+r.event_id,["","Критическое","Ошибка","Предупреждение","Информация","Подробно"][r.level],Theme.observationTime(r.event_time))
        return values.concat((r.metrics||[]).map(measurement)).filter(Boolean).join("   ·   ")
    }
    RowLayout {
        visible: !view.files && view.readable && !!view.snapshot; Layout.fillWidth: true
        Choice { id: eventLevel; objectName: "levelFilter"; visible: view.category === "events"; model: ["Все уровни", "Ошибка", "Критическое", "Предупреждение", "Информация", "Подробно"]; onActivated: view.filter() }
        Entry { id: search; objectName: "filter-" + view.category; onTextEdited: searchDelay.restart(); Layout.fillWidth: true; maximumLength: 128; placeholderText: view.inventory ? "Модель, слот или драйвер" : "Поиск по названию"; onAccepted: view.filter() }
        MarvinButton { glyph: "magnifying-glass"; hint: "Найти"; onClicked: view.filter() }
    }
    Flow {
        visible: view.inventory && view.readable && !!view.snapshot
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 6
        Repeater {
            model: [["", "Все"], ["processor","CPU"], ["board","Плата"], ["bios","BIOS"],
                    ["dimm","ОЗУ"], ["monitor","Мониторы"], ["pnp","Устройства"]]
            MarvinButton {
                required property var modelData
                objectName: "hardware-filter-" + modelData[0]
                text: modelData[1]; typeSize: 14
                selected: modelData[0] ? view.group === modelData[0] : !view.query
                count: view.result.snapshot?.sources?.find(s => s.source === modelData[0])?.rows ?? null
                onClicked: { search.text = ""; view.filter(modelData[0]) }
            }
        }
    }
    Loader { active: !view.files && view.readable; visible: active; Layout.fillWidth: true
        sourceComponent: SystemObservations { inspection: view }
    }
    RowLayout { visible: !view.files && (view.offset > 0 || view.result.next_offset != null)
        MarvinButton { text: "Назад"; enabled: view.offset > 0; onClicked: { view.offset = Math.max(0, view.offset - 15); view.fetch("read", false, true) } }
        MarvinButton { text: "Далее"; enabled: view.result.next_offset != null; onClicked: { view.offset = view.result.next_offset; view.fetch("read", false, true) } }
    }
}

