import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: view
    required property string category
    required property string title
    required property string drive
    required property var scopes
    readonly property var matching:scopes.filter(s=>drive && s.path.replace(/\\/g,"/").toLowerCase().split("/")[0]===drive.replace(/\\/g,"/").toLowerCase().split("/")[0])
    required property string savedScope
    signal scopeChosen(string token)
    readonly property int selectedScope: Math.max(0, matching.findIndex(s => s.id === savedScope))
    readonly property var scope: matching[selectedScope] || ({})
    readonly property string folder:scope.path||""
    readonly property string scopeToken: scope.id || ""
    readonly property bool shown: visible && !!Window.window && Window.window.visible && Window.window.visibility !== Window.Minimized
    required property bool running
    property var result: ({})
    property string ticket: ""
    property int offset: 0
    property string job: ""
    property string snapshot: ""
    property string query: ""
    property bool candidates: false
    readonly property bool extended: ["resources","processes","applications"].includes(category)
    readonly property bool files: category === "files"
    readonly property var summary: result.summary || ({})
    readonly property bool pendingJob: ["queued","running","cancelling"].includes(result.state)
    readonly property bool scoped: folder.length && drive.length && folder.replace(/\\/g,"/").toLowerCase().split("/")[0] === drive.replace(/\\/g,"/").toLowerCase().split("/")[0]
    function allowed(name) { return panel.grants.some(g=>g.name===name && g.enabled) }
    readonly property bool readable: running && allowed(files?"system_file_metadata":"system_inventory")
        && (!["adapters","connections","reachability"].includes(category) || allowed("system_network"))
        && (category!=="events" || allowed("system_event_metadata"))
    readonly property bool canStart: readable && allowed("jobs") && (!files || scoped)
    function fetch(action, pulse) {
        if (!shown || !readable || !category) return
        let payload = {category:category,action:action,drive:drive,offset:offset,query:query,candidates:candidates}
        if(category==="events" && eventLevel.currentIndex>0) payload.events={level:[0,2,1,3,4,5][eventLevel.currentIndex]}
        if(files && scope.id)payload.scope_id=scope.id
        if (job && action==="read") payload.job=job
        if (snapshot && action==="read" && files) payload.snapshot=snapshot
        if (snapshot && pulse) payload.known=snapshot
        ticket=panel.inspectPage("system_inspection",payload)
    }
    Timer { id: readSelection; interval: 0; onTriggered: view.fetch("read") }
    function reset() {
        readSelection.stop(); poll.stop(); searchDelay.stop(); ticket=""; job=""; snapshot=""; offset=0; result=({})
        if (shown && readable) readSelection.restart()
    }
    function refresh() { offset=0; job=""; snapshot=""; fetch("collect") }
    function filter() { offset=0; query=search.text; fetch("read") }
    Timer { id:searchDelay; interval:150; onTriggered:view.filter() }
    Timer { id: poll; interval: 800; onTriggered: if (!view.ticket) view.fetch("read", true) }
    onCategoryChanged: reset()
    onReadableChanged: reset()
    onFolderChanged: if(files) reset()
    onScopeTokenChanged: if(files) reset()
    onDriveChanged: if(files) reset()
    onShownChanged: reset()
    Component.onCompleted: reset()
    Connections {
        target: panel
        function onAccessChanged() { if (view.files) view.reset() }
        function onInspectionPulse() {
            if (view.shown && view.readable && !view.files && !view.ticket && !view.pendingJob)
                view.fetch("read", true)
        }
        function onInspectionReady(id, data) {
            if(id!==view.ticket || !view.readable || !view.shown) return
            view.ticket=""
            if (data.unchanged) {
                if (data.monitoring!==undefined && (data.monitoring!==view.result.monitoring || data.stale!==view.result.stale))
                    view.result=Object.assign({},view.result,{monitoring:data.monitoring,stale:data.stale})
                return
            }
            view.result = data.report_unchanged
                ? Object.assign({}, view.result, {job:"", error:"", progress_entries:null}, data)
                : data
            if (view.files) {
                view.snapshot = data.snapshot_id || ""
                view.job = view.pendingJob ? (data.job || "") : ""
            } else {
                if (data.job) view.job=data.job
                if (data.snapshot_id) {view.snapshot=data.snapshot_id; view.job=""}
            }
            if(view.pendingJob) poll.restart()
        }
    }
    spacing: 12
    SectionTitle { Layout.fillWidth:true; title:view.title; subtitle:view.files ? (view.scoped ? "Область анализа · "+view.folder : "Логический размер доступных файлов") :
        view.result.snapshot?.completed_at ? "Наблюдение · "+Theme.observationTime(view.result.snapshot.completed_at) : "Сохранённые наблюдения Windows" }
    Choice {
        id: scopeChoice; objectName: "fileScopeChoice"
        visible: view.files && view.matching.length > 0; Layout.fillWidth: true
        model: view.matching.map(s => s.path)
        currentIndex: view.selectedScope
        onActivated: index => view.scopeChosen(view.matching[index].id)
    }
    Loader { active:view.files && view.readable && !!view.scope.id; visible:active; Layout.fillWidth:true
        sourceComponent:FileIndexView { selection:view.scope.id || "" }
    }
    SectionTitle {
        visible: view.files; Layout.fillWidth: true
        Layout.topMargin: 8; glyph: "list-checks"; title: "Ручной отчёт"
        subtitle: "Отдельный снимок файлов для поиска и подготовки очистки."
    }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:8
        MarvinButton { objectName:"collect-"+view.category; text:view.files ? (view.folder && view.scoped && view.folder.replace(/[\\/]+$/,"").toLowerCase() !== view.drive.replace(/[\\/]+$/,"").toLowerCase() ? "Сканировать папку":"Сканировать диск")  : view.extended ? "Подробная диагностика" : "Обновить"
            glyph:"arrows-clockwise"; enabled:view.canStart && !view.ticket && !view.pendingJob; onClicked:view.refresh() }
        MarvinButton { visible:view.files; text:"Выбрать папку или диск"; glyph:"folder"; enabled:view.running; onClicked:panel.chooseFiles() }
        MarvinButton { objectName:"cancel-inspection"; visible:view.pendingJob; text:"Отменить"; enabled:!!view.job && view.result.state!=="cancelling"; onClicked:panel.cancelJob(view.job) }
    }
    Notice {
        Layout.fillWidth:true
        visible:!!message
        warning:!!view.result.error || !view.readable || !!view.summary.partial
        message: !view.running ? "Подсистема System отключена." : !view.readable ? "В настройках доступа разрешите " +
            (view.files?"анализ файлов в выбранной папке":view.category==="events"?"диагностику и метаданные журнала событий": ["adapters","connections","reachability"].includes(view.category)?"диагностику и сетевые сведения":"диагностику оборудования и программ")+"."
            : view.result.error ? Theme.error(view.result.error)
            : view.files && !view.scoped ? "Для этого тома выберите локальную папку или корень диска. Область поиска задаёт пользователь."
            : view.pendingJob && view.files ? (view.result.state==="cancelling" ? "Отмена сканирования" : Theme.status(view.result.state))
                + (view.result.progress_entries==null ? "" : " · проверено имён: "+view.result.progress_entries)
                + "\nЗадача "+view.job
            : view.pendingJob ? Theme.status(view.result.state)+" · источники: "+(view.result.current||0)+" / "+(view.result.total||"—")
            : view.files && !view.allowed("jobs") ? "Для нового сбора включите разрешение на задачи."
            : view.result.monitoring === false ? "Фоновый сбор этой категории выключен."
            : view.result.failed_attempt ? "Сбор "+Theme.observationTime(view.result.failed_attempt.completed_at)+" завершился ошибкой. Показано последнее доступное наблюдение."
            : view.result.stale ? "Последнее наблюдение устарело. Показаны сохранённые данные."
            : view.result.state==="empty" ? (view.files ? "Ручной отчёт ещё не создан." : view.extended ? "" : "Ожидаем первое наблюдение Windows.")
            : view.ticket && !view.snapshot ? "Чтение данных…"
            : view.result.state==="cancelled" ? "Сбор отменён." : view.summary.partial ? "Часть путей исключена: "+Object.entries(view.summary.skipped||{}).map(x=>view.reason(x[0])+" · "+x[1]).join(", ") : ""
    }
    function reason(code) {
        return ({component_missing:"компонент датчиков не установлен",component_incompatible:"версия компонента несовместима",driver_unavailable:"подписанный драйвер недоступен",namespace_missing:"пространство WMI не зарегистрировано",class_missing:"класс датчиков WMI отсутствует",access_denied:"отказ Windows",no_sensor:"датчик отсутствует",not_reported:"источник не сообщил значение",unsupported:"провайдер недоступен",source_unavailable:"источник недоступен",timeout:"истекло время",size_limit:"лимит выдачи",invalid_source_data:"некорректные данные",protected:"защищённые пути",entry_unavailable:"файл недоступен",directory_unavailable:"папка недоступна",reparse_point:"точки повторной обработки",different_volume:"другой том"})[code]||code
    }
    function bytes(n) { if(n==null)return "—"; if(n<1024)return n+" Б"; if(n<1048576)return (n/1024).toFixed(1)+" КиБ"; if(n<1073741824)return (n/1048576).toFixed(1)+" МиБ";return (n/1073741824).toFixed(2)+" ГиБ" }
    function measurement(m) {
        const labels={fan_speed:"Скорость вентилятора",voltage:"Напряжение",power:"Мощность",free:"Свободно",capacity:"Ёмкость",working_set:"Рабочая память",temperature:"Температура",clock:"Частота",cores:"Ядра",logical_processors:"Логические процессоры",gpu_load:"Загрузка GPU",cpu_load:"Загрузка CPU",cpu_min_interval_load:"Минимальная загрузка",cpu_sample_duration:"Интервал",ram_total:"Всего ОЗУ",ram_available:"Доступно ОЗУ",vram_total:"Видеопамять",vram_used:"Занято видеопамяти",latency:"Задержка",link_speed:"Скорость",uptime:"Время работы",wear:"Износ",power_on:"Наработка",read_uncorrected:"Ошибки чтения",write_uncorrected:"Ошибки записи",kernel_cpu_time:"Время ядра",user_cpu_time:"Время пользователя"}
        const units={rpm:" об/мин",volts:" В",watts:" Вт",percent:" %",celsius:" °C",seconds:" с",ms:" мс",MHz:" МГц",Mbps:" Мбит/с",hours:" ч",count:""}
        return (labels[m.name]||m.name)+" · "+(m.value==null?reason(m.reason): m.unit==="bytes"?bytes(m.value):Number(m.value.toFixed(2))+(units[m.unit]||""))
    }
    function details(r) {
        if(files)return bytes(r.bytes)+(r.provider?" · кандидат на очистку":"")
        let role=({user:"Пользовательский том",system:"Том Windows",service:"Служебный раздел",recovery:"Раздел восстановления",unknown:"Назначение не установлено"})[r.volume_role]
        let values=[r.kind==="volume"?role:null,r.publisher,r.version,r.manufacturer,r.filesystem,r.health,r.state,r.start_mode,r.local_address,r.remote_address]
        if(r.pid!=null)values.push("PID "+r.pid)
        if(r.created_at)values.push("Запуск "+Theme.observationTime(r.created_at))
        if(r.event_id!=null)values.push("Событие "+r.event_id,["","Критическое","Ошибка","Предупреждение","Информация","Подробно"][r.level],Theme.observationTime(r.event_time))
        return values.concat((r.metrics||[]).map(measurement)).filter(Boolean).join("   ·   ")
    }
    RowLayout {
        visible:view.readable && !!view.snapshot; Layout.fillWidth:true
        Choice { id:eventLevel; objectName:"levelFilter"; visible:view.category==="events"; model:["Все уровни","Ошибка","Критическое","Предупреждение","Информация","Подробно"]; onActivated:view.filter() }
        Entry { id:search; objectName:"filter-"+view.category; onTextEdited:searchDelay.restart(); Layout.fillWidth:true; maximumLength:128; placeholderText:"Поиск по названию"; onAccepted:view.filter() }
        MarvinButton { glyph:"magnifying-glass"; hint:"Найти"; onClicked:view.filter() }
        MarvinButton {visible:view.files; text:"Кандидаты"; selected:view.candidates; onClicked:{view.candidates=!view.candidates;view.filter()}}
    }
    Loader {
        active: !view.files && view.readable
        visible: active; Layout.fillWidth: true
        sourceComponent: SystemObservations { inspection: view }
    }
    Card {
        visible:view.files && !!view.result.summary; Layout.fillWidth:true; spacing:10
        SectionTitle { Layout.fillWidth:true; title:"Последний готовый отчёт"
            subtitle: (view.result.completed_at ? Theme.observationTime(view.result.completed_at)
                : view.result.measured_at ? "Измерено "+Theme.observationTime(view.result.measured_at) : "Время снимка неизвестно")
                +" · "+view.bytes(view.summary.logical_bytes)+" · файлов "+(view.summary.entries??"—") }
        Repeater {
            model:Object.entries(view.summary.groups||{}).sort((a,b)=>b[1]-a[1])
            RowLayout {required property var modelData; Layout.fillWidth:true
                Txt {Layout.fillWidth:true; text:modelData[0]==="."?"Файлы в корне":modelData[0]; elide:Text.ElideMiddle}
                Bar {Layout.preferredWidth:Math.min(150,view.width/4); value:view.summary.logical_bytes ? 100*modelData[1]/view.summary.logical_bytes:0; ink:Theme.blue}
                Txt {text:view.bytes(modelData[1])}
            }
        }
    }
    Card {
        Layout.fillWidth:true; visible:view.files && !!view.snapshot; spacing:7
        Txt {visible:!(view.result.items||[]).length; text:"По выбранным условиям записей нет."; color:Theme.muted}
        Repeater {
            model:view.files ? view.result.items||[] : []
            ColumnLayout {required property var modelData; Layout.fillWidth:true; spacing:2
                Txt { Layout.fillWidth:true; text:modelData.name||modelData.path||"—"; strong:true; wrapMode:Text.WrapAnywhere }
                Txt { Layout.fillWidth:true; text:view.details(modelData); visible:!!text; wrapMode:Text.WrapAnywhere; color:Theme.muted; size:13 }

                Rectangle {Layout.fillWidth:true;implicitHeight:1;color:Theme.border}
            }
        }
    }
    RowLayout {visible:view.offset>0 || view.result.next_offset!=null
        MarvinButton {text:"Назад";enabled:view.offset>0;onClicked:{view.offset=Math.max(0,view.offset-15);view.fetch("read")}}
        MarvinButton {text:"Далее";enabled:view.result.next_offset!=null;onClicked:{view.offset=view.result.next_offset;view.fetch("read")}}
    }
    Loader {
        active:view.files && view.readable && view.scoped; visible:active; Layout.fillWidth:true
        sourceComponent:FileActions { folder:view.folder; scopeId:view.scope.id||""; scan:view.snapshot }
    }
}

