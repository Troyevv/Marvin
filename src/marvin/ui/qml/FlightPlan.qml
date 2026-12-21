import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id:root
    objectName:"courierPlan"
    property var flight:({})
    property bool opened:false
    signal destination(var target)
    property var plan:({})
    property var preview:null
    property var chosen:[]
    property string operation:""
    property string pinned:""
    property string ticket:""
    property string action:""
    property string error:""
    property bool editing:false
    property bool assistant:false
    signal engineeringRequested(string goal)
    function ledger(){engineeringRequested(technical?rows[0].target.id:"")}
    property string tab:""
    property string resumeId:""
    property string engineeringId:""
    property string obstacle:""
    property bool explain:false
    property bool reasons:false
    property bool instant:false
    readonly property bool wide:width>=1050 && height>=490
    readonly property bool attention:!!next?.obstacle || next?.status==="blocked" || next?.status==="check"
    property string feedback:""
    readonly property bool history:tab==="history"
    readonly property bool opportunities:tab==="options" && !preview
    readonly property bool freeFlight:assistant && plan.status==="empty" && !plan.options?.length &&
        !plan.engineering?.length && !plan.paused?.length && !history && !preview
    readonly property bool technical:rows[0]?.kind==="acquire_materials" && !list.selecting
    readonly property bool running:active && !editing && !preview && tab==="plan"
    readonly property var materials:(preview?.materials || plan.materials || []).slice().sort((a,b)=>(b.deficit||0)-(a.deficit||0))
    readonly property int completed:rows.filter(r=>r.status==="done").length
    readonly property var changes:{
        if(!preview || operation!=="revise")return []
        const old=plan.rows.filter(r=>r.status!=="done"), revised=rows.filter(r=>r.status!=="done")
        const describe=r=>port(r.target)+" · № "+r.key
        const result=[]
        for(const row of old){
            const after=revised.find(r=>r.key===row.key)
            if(!after)result.push("Убрать · "+describe(row))
            else if(port(row.target)!==port(after.target))result.push(describe(row)+" → "+port(after.target))
        }
        for(const row of revised)if(!old.some(r=>r.key===row.key))result.push("Добавить · "+describe(row))
        if(!result.length)result.push("Порядок · "+old.map(r=>r.key).join(" → ")+"  /  "+revised.map(r=>r.key).join(" → "))
        return result
    }
    property bool ready:false
    property string requested:""
    readonly property string source:flight.active ? [flight.context,flight.hud?.ship,flight.vehicle,flight.assistant?.title,flight.assistant?.detail,flight.plan_cursor||flight.journal_key,flight.plan_group||"",flight.route?.revision||"",flight.route?.status||"",flight.route?.jump_index||0,flight.plan_key||"",flight.plan_revision||0].join("/") : ""
    readonly property bool busy:!!ticket
    readonly property bool active:plan.status==="active"
    readonly property bool paused:plan.status==="paused"
    readonly property var rows:preview ? preview.rows : plan.rows||[]
    readonly property var next:rows.find(r=>r.status!=="done")
    readonly property var verbs:({start:"Принять план",revise:"Принять изменения",pause:"Отложить",resume:"Продолжить",cancel:"Отменить план"})
    readonly property var stages:({active:"В работе",paused:"На паузе",completed:"Цель достигнута",cancelled:"Отменён",empty:"Выберите контракты"})
    readonly property var decisions:({start:"План принят",revise:"Изменён состав или порядок",pause:"Пауза",resume:"Возобновление",cancel:"Отмена плана",block:"Препятствие",unblock:"Препятствие снято"})
    spacing:10

    // Only the verified system/market pair may collapse two obligations.
    // Keep individual evidence and put outstanding visits in execution order.
    function groupByStop(entries){
        const groups=[]
        for(const row of entries){
            const target=row.target||row
            const id=target.stop||row.group
            let stop=id && groups.find(s=>s.id===id)
            if(!stop){
                stop={id:id,target:target,items:[],basis:"",number:0}
                groups.push(stop)
            }
            stop.items.push(row)
            if(row.status!=="done" && target.basis)stop.basis=target.basis
        }
        let number=0
        for(const stop of groups)if(stop.id || stop.items[0]?.kind && stop.items[0].kind!=="courier")stop.number=++number
        return groups
    }
    readonly property var entries:list.selecting ? plan.options||[] : rows
    readonly property var stops:groupByStop(entries)
    readonly property var totals:{
        const included=list.selecting?entries.filter(r=>chosen.includes(r.key)):entries
        const groups=groupByStop(included)
        const systems=[],rewards=[]
        for(const row of included){
            const t=row.target||row
            if(t.system && !systems.includes(t.system.toLowerCase()))systems.push(t.system.toLowerCase())
            if(typeof t.reward==="number")rewards.push(t.reward)
        }
        const amount=rewards.reduce((a,b)=>a+b,0)
        const ports=groups.filter(s=>!!s.id).length
        return {systems:systems.length,ports:ports,unknown:groups.length-ports,
                count:included.length,known:rewards.length,
                sum:rewards.length && Number.isSafeInteger(amount)?FlightTheme.number(amount," CR"):"—"}
    }
    function stamp(t){
        if(!t || !Number.isFinite(Date.parse(t)))return "Срок неизвестен"
        const iso=new Date(t).toISOString()
        return iso.slice(8,10)+"."+iso.slice(5,7)+"  "+iso.slice(11,16)+" UTC"
    }
    function port(t){return (t.system||"Система неизвестна")+"  /  "+(t.station||"Уточните порт")}
    function reload(){
        if(!ready || !opened || busy || !source)return
        requested=source
        request("overview","")
    }
    function request(mode,op){
        action=mode
        operation=op
        error=""
        const args=mode==="overview"?{}:{context:plan.context,revision:plan.revision,operation:op,
            selection:op==="start" || op==="revise"?chosen:[]}
        if(op==="resume" && resumeId)args.plan_id=resumeId
        if(op==="start" && engineeringId){args.engineering_id=engineeringId;args.selection=[]}
        if(op==="block")args.obstacle=obstacle
        if(args.selection?.includes(pinned))args.pinned=pinned
        if(mode==="apply"){args.key=preview.key;args.digest=preview.digest}
        ticket=panel.planRequest(mode,args)
    }
    function switchTab(name){
        if(busy)return
        tab=name;reasons=false;explain=false;feedback=""
        resumeId="";engineeringId="";instant=false;preview=null
        editing=name==="options" && !active
        chosen=[];pinned=""
    }
    function direct(op){
        instant=true
        request("preview",op)
    }
    function edit(){
        switchTab("plan")
        editing=true;preview=null;pinned=active?plan.pinned||"":""
        chosen=active?rows.filter(r=>r.status!=="done" && plan.options.some(o=>o.key===r.key)).map(r=>r.key):[]
    }
    function reset(){
        plan={};chosen=[];pinned="";ticket="";editing=false;preview=null;tab="";error="";requested="";resumeId="";engineeringId="";instant=false;reasons=false;explain=false;feedback=""
    }
    onSourceChanged:{
        if(!source || (plan.context && plan.context!==flight.context))reset()
        if(requested!==source)reload()
    }
    onOpenedChanged:if(opened)reload()
    Component.onCompleted:{ready=true;reload()}
    Connections {
        target:panel
        function onPlanResult(id,data){
            if(id!==root.ticket)return
            root.ticket=""
            if(root.requested!==root.source || (root.action==="apply" && !data.error)){
                if(root.action==="apply"){
                    root.switchTab("plan")
                } else if(root.action==="preview"){
                    root.instant=false
                    root.feedback="Данные изменились · повторите выбор"
                }
                root.preview=null
                root.reload()
                return
            }
            if(data.error){
                root.instant=false;root.error=data.error;root.engineeringId=""
                root.preview=null
                return
            }
            if(root.action==="overview"){
                if(data.context!==root.flight.context){root.reset();return}
                if(root.preview)root.feedback="Данные изменились · пересчитайте план"
                root.plan=data
                root.preview=null
                root.chosen=root.chosen.filter(k=>data.options.some(o=>o.key===k))
                if(!data.options.some(o=>o.key===root.pinned && o.verified))root.pinned=""
                if(!root.tab)root.switchTab(root.freeFlight || root.active || !root.assistant && root.paused ? "plan":"options")
                if(root.opportunities)root.editing=!root.active
            } else {
                root.preview=data
                if(root.instant){
                    root.instant=false
                    root.request("apply",root.operation)
                }
            }
        }
    }

    RowLayout {
        Layout.fillWidth:true
        Txt {text:root.assistant?"Помощник":"Курьерские задания";strong:true;size:root.wide?32:22;color:FlightTheme.paper;Layout.fillWidth:true}
        Txt {
            Layout.maximumWidth:root.width*.45;maximumLineCount:2;elide:Text.ElideRight
            text:[root.flight.system,root.plan.ship].filter(Boolean).join("   ·   ");color:FlightTheme.bright
        }
        FlightButton {text:"Все миссии";onClicked:panel.openFlightSectionDetail("missions")}
        FlightButton {text:"Обновить";enabled:!!root.source && !root.busy;onClicked:root.reload()}
    }
    RowLayout {
        Layout.fillWidth:true;spacing:5
        Repeater {
            model:[["plan","План"],["options","Возможности"],["history","История"]]
            FlightButton {
                required property var modelData
                objectName:"assistantTab_"+modelData[0]
                text:modelData[1];selected:root.tab===modelData[0];enabled:!root.busy
                onClicked:root.switchTab(modelData[0])
            }
        }
        Txt {Layout.fillWidth:true;text:root.feedback;color:FlightTheme.good;maximumLineCount:2;elide:Text.ElideRight}
    }
    Txt {
        visible:!root.source || !!root.error
        text:root.error || "Дождитесь подтверждения игровой сессии"
        Layout.fillWidth:true;color:FlightTheme.caution
    }
    RowLayout {
        visible:!!root.plan.status
        Layout.fillHeight:true;Layout.fillWidth:true;spacing:13
        FlightFrame {
            Layout.fillWidth:true;Layout.preferredWidth:root.width*.60;Layout.fillHeight:true
            fill:FlightTheme.well;prominent:true
            Flickable {
                id:detailsView
                anchors.fill:parent;anchors.margins:15;clip:true
                Connections {
                    target:root
                    function onTabChanged(){detailsView.contentY=0}
                    function onPreviewChanged(){detailsView.contentY=0}
                    function onReasonsChanged(){if(root.reasons)Qt.callLater(detailsView.showEnd)}
                    function onExplainChanged(){if(root.explain)Qt.callLater(detailsView.showEnd)}
                }
                function showEnd(){contentY=Math.max(0,contentHeight-height)}
                contentWidth:width;contentHeight:summary.implicitHeight
                ScrollBar.vertical:ScrollBar {}
                ColumnLayout {
                    id:summary;width:parent.width-10;spacing:root.width<990?7:13
                    Item {visible:root.running && root.wide;Layout.preferredHeight:12}
                    Txt {
                        Layout.fillWidth:true;size:14;color:FlightTheme.ink;strong:true
                        text:root.history?"ИСТОРИЯ  /  ПАУЗА":root.preview?"ПРОВЕРКА  /  "+(root.verbs[root.operation]||"Проверка"):
                            root.opportunities?"ЛОКАЛЬНЫЕ ВОЗМОЖНОСТИ":root.freeFlight?"СВОБОДНЫЙ ПОЛЁТ":root.active?"ТЕКУЩЕЕ ДЕЙСТВИЕ":root.stages[root.plan.status]||""
                    }
                    Txt {
                        objectName:"planAction";Layout.fillWidth:true;strong:true;size:root.width<990?24:root.wide?36:30;color:FlightTheme.paper
                        text:root.history?"Решения и подтверждения":root.preview?
                            (root.operation==="revise"?"Что меняется":root.technical && root.operation==="start"?(root.rows[0]?.target.title||"Инженерия"):(root.verbs[root.operation]||"Проверка")):
                            root.freeFlight?(root.opportunities?"Нет доступных целей":"Нет активного плана"):
                            root.opportunities?(root.active?"План уже выполняется":"Выберите цель"):
                            root.editing?"Измените оставшиеся остановки":root.active?root.next?.instruction||"":
                            root.paused?"План на паузе":root.plan.status==="empty"?"Нет активного плана":root.stages[root.plan.status]||""
                    }
                    Txt {
                        visible:root.running || root.history || root.paused && !root.editing
                        text:root.history?"Решения игрока и игровые факты показаны отдельно. Время указано по UTC.":
                             "Цель  ·  "+(root.plan.title||"")
                        Layout.fillWidth:true;color:FlightTheme.bright
                    }
                    Repeater {
                        model:root.history ? root.rows.filter(r=>r.status==="done") : []
                        Txt {
                            required property var modelData
                            Layout.fillWidth:true;color:FlightTheme.good
                            text:"✓  "+(modelData.kind==="courier"?
                                root.port(modelData.target)+" · № "+modelData.key+" · "+root.stamp(modelData.evidence):
                                modelData.target.name+" · "+modelData.reason)
                        }
                    }
                    Txt {
                        visible:root.freeFlight || root.opportunities;Layout.fillWidth:true;color:FlightTheme.bright
                        text:root.freeFlight?"Навигация, журнал экспедиции и полевой прибор работают без плана. Маршрут задаётся на карте Галактики в игре.":
                            root.active?"Поставьте текущий план на паузу, чтобы начать другой.":
                            "Выберите принятые курьерские задания справа или активную инженерную цель текущего корабля."
                    }
                    Repeater {
                        model:root.opportunities && !root.active ? root.plan.engineering||[] : []
                        RowLayout {
                            required property var modelData
                            Layout.fillWidth:true
                            Txt {Layout.fillWidth:true;strong:true;color:FlightTheme.paper;text:modelData.title+(modelData.focused?" · В фокусе":"")}
                            FlightButton {
                                objectName:"engineeringPreview";text:"Посмотреть план";enabled:!root.busy
                                onClicked:{root.engineeringId=modelData.id;root.request("preview","start")}
                            }
                        }
                    }
                    Repeater {
                        model:root.history || root.opportunities ? root.plan.paused||[] : []
                        RowLayout {
                            required property var modelData
                            Layout.fillWidth:true
                            Txt {Layout.fillWidth:true;strong:true;color:FlightTheme.paper;text:[modelData.title,modelData.target,root.stamp(modelData.changed)].filter(Boolean).join("  ·  ")}
                            FlightButton {
                                visible:!root.active;text:"Продолжить";enabled:!root.busy
                                onClicked:{root.switchTab("plan");root.resumeId=modelData.id;root.direct("resume")}
                            }
                        }
                    }
                    Txt {
                        visible:!!root.preview && !!root.preview.focus && root.operation==="start"
                        text:"На HUD будет новый план. Инженерная цель «"+(root.preview?.focus||"")+"» и резервы сохранятся."
                        Layout.fillWidth:true;color:FlightTheme.caution
                    }
                    Txt {
                        visible:root.changes.length>0;Layout.fillWidth:true;color:FlightTheme.caution
                        text:"Цель · "+(root.plan.title||"")+"  ·  Сохранено этапов "+root.completed+"\n"+root.changes.join("\n")
                    }
                    ColumnLayout {
                        visible:!root.history && !root.technical && root.totals.count>0 && (list.selecting || !!root.preview)
                        Layout.fillWidth:true;spacing:4
                        RowLayout {
                            Layout.fillWidth:true;spacing:10
                            Repeater {
                                model:[["Систем",root.totals.systems],["Остановок",root.totals.ports],["Миссий",root.totals.count]]
                                ColumnLayout {
                                    required property var modelData
                                    Layout.fillWidth:true;spacing:1
                                    Txt {text:modelData[0];size:12;color:FlightTheme.muted}
                                    Txt {text:String(modelData[1]);size:21;strong:true;color:FlightTheme.paper}
                                }
                            }
                        }
                        Txt {
                            visible:root.totals.unknown>0;Layout.fillWidth:true;size:13;color:FlightTheme.caution
                            text:"Уточнить порт · "+root.totals.unknown
                        }
                        Txt {
                            objectName:"planReward";Layout.fillWidth:true;color:FlightTheme.good;strong:true;size:15
                            text:"Награда  "+root.totals.sum+(root.totals.known!==root.totals.count?
                                "  ("+root.totals.known+" из "+root.totals.count+")":"")
                        }
                        Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                    }
                    Txt {
                        visible:!(root.running && root.wide) && !root.history && !root.opportunities && !!root.next && root.next.kind!=="acquire_materials" && (!root.editing || !!root.preview) && (root.plan.status!=="cancelled" || !!root.preview)
                        Layout.fillWidth:true;strong:true;size:21;color:FlightTheme.paper
                        text:root.next?(root.technical?root.next.target.name:root.port(root.next.target)):""
                    }
                    Txt {
                        visible:!root.history && !root.opportunities && !!root.next && (!root.editing || !!root.preview)
                        text:root.next?(root.next.obstacle || root.next.reason || ""):"";Layout.fillWidth:true;color:FlightTheme.bright
                    }
                    Rectangle {
                        visible:root.running && root.wide
                        Layout.fillWidth:true;implicitHeight:place.implicitHeight+26
                        color:FlightTheme.well
                        Rectangle {width:3;height:parent.height;color:root.attention?FlightTheme.caution:FlightTheme.ink}
                        RowLayout {
                            id:place;anchors.verticalCenter:parent.verticalCenter
                            x:16;width:parent.width-32;spacing:18
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:4
                                Txt {text:"МЕСТО ИЛИ ОБЪЕКТ";size:12;color:FlightTheme.muted}
                                Txt {
                                    Layout.fillWidth:true;strong:true;size:21;color:FlightTheme.paper
                                    text:root.next?(root.technical?root.next.target.name:root.port(root.next.target)):""
                                }
                            }
                            Txt {
                                Layout.maximumWidth:place.width*.39;size:15
                                text:root.attention?"Нужна проверка":"Локальное сопровождение"
                                color:root.attention?FlightTheme.caution:FlightTheme.ink
                            }
                        }
                    }
                    Txt {
                        readonly property int count:root.next?.group?root.rows.filter(r=>r.group===root.next.group && r.status==="pending").length:0
                        visible:count>1 && !root.history && !root.opportunities && (!root.editing || !!root.preview)
                        Layout.fillWidth:true;color:FlightTheme.good;text:"Заданий в этом порту · "+count
                    }
                    Txt {
                        visible:!root.technical && root.editing && !!root.preview && !!root.pinned && root.chosen.includes(root.pinned)
                        text:"Закреплена остановка задания № "+root.pinned
                        Layout.fillWidth:true;color:FlightTheme.ink
                    }
                    Txt {
                        visible:!root.history && !root.opportunities && !!root.next && !!root.next.group && !!root.flight.guidance?.target &&
                            String(root.flight.guidance.target.market_id)!==root.next.group.split("/")[1]
                        text:"Сейчас сопровождение ведёт к другой станции. Проверьте цель перед вылетом."
                        Layout.fillWidth:true;color:FlightTheme.caution
                    }
                    ColumnLayout {
                        visible:root.technical && root.materials.length>0 && !root.history;Layout.fillWidth:true;spacing:5
                        property bool all:false
                        Repeater {
                            model:root.materials.length?[null].concat(parent.all?root.materials:root.materials.slice(0,4)):[]
                            RowLayout {
                                required property var modelData
                                id:material
                                Layout.fillWidth:true
                                Txt {text:material.modelData?.name || "Материал";Layout.fillWidth:true;color:FlightTheme.paper;size:14}
                                Repeater {
                                    model:[["needed","Нужно"],["stock","Есть"],["other_reserve","Резерв"],["deficit","Добрать"]]
                                    Txt {
                                        required property var modelData
                                        Layout.preferredWidth:58;horizontalAlignment:Text.AlignRight;size:13
                                        color:modelData[0]==="deficit" && material.modelData?.deficit?FlightTheme.caution:FlightTheme.bright
                                        text:material.modelData?String(material.modelData[modelData[0]]??"—"):modelData[1]
                                    }
                                }
                            }
                        }
                        FlightButton {
                            visible:root.materials.length>4
                            text:parent.all?"Свернуть":"Все материалы · "+root.materials.length
                            onClicked:parent.all=!parent.all
                        }
                    }
                    Flow {
                        Layout.fillWidth:true;spacing:6
                        visible:!root.history && !root.opportunities && !root.editing && !!root.next && root.next.kind!=="acquire_materials"
                        FlightButton {
                            objectName:"planDestination";text:"Назначение";glyph:"flag"
                            visible:root.running && root.next?.status==="pending" && !!root.next.group
                            enabled:!root.busy && !root.error
                            onClicked:{
                                const ids=root.next.group.split("/")
                                root.destination({system:root.next.target.system,station:root.next.target.station,address:ids[0],market:ids[1]})
                            }
                        }
                        Repeater {
                            model:root.technical?[["Цель",root.next?.target.name]]:[["Система",root.next?.target.system],["Станция",root.next?.target.station]]
                            FlightButton {
                                required property var modelData
                                objectName:"planCopy"+modelData[0];visible:!!modelData[1];glyph:"copy";text:modelData[0];hint:"Копировать "+(modelData[1]||"")
                                onClicked:{panel.copy(modelData[1]);root.feedback="Скопировано · "+modelData[1]}
                            }
                        }
                    }
                    Flow {
                        visible:root.running;enabled:!root.busy;Layout.fillWidth:true;spacing:6
                        FlightButton {
                            objectName:"planBlock";text:root.next?.obstacle?"Снять препятствие":"Не могу выполнить"
                            selected:root.reasons
                            onClicked:if(root.next?.obstacle)root.direct("unblock");else root.reasons=!root.reasons
                        }
                        FlightButton {
                            text:"Нужна альтернатива"
                            onClicked:{
                                if(root.technical){
                                    root.explain=true
                                    root.feedback="Варианты обмена · в ведомости материалов"
                                    root.ledger()
                                } else {
                                    root.edit()
                                    root.feedback="Выберите другой порт или измените состав"
                                }
                            }
                        }
                        FlightButton {text:"Объясни, что делать";selected:root.explain;onClicked:root.explain=!root.explain}
                    }
                    Flow {
                        visible:root.reasons && root.running;enabled:!root.busy;Layout.fillWidth:true;spacing:6
                        Repeater {
                            model:[["docking","Не могу пристыковаться"],["board","Нет заданий"],["materials","Не хватает ресурсов"],["service","Услуга недоступна"],["other","Другая причина"]]
                            FlightButton {
                                required property var modelData
                                objectName:"planReason_"+modelData[0];text:modelData[1];typeSize:13
                                onClicked:{root.obstacle=modelData[0];root.direct("block")}
                            }
                        }
                    }
                    Txt {
                        visible:root.explain && root.running;Layout.fillWidth:true;color:FlightTheme.paper
                        text:root.technical?"Откройте ведомость в «Корабле». Проверьте запас с учётом других резервов, чертёж, уровень и эффект в указанном слоте.":
                            "Скопируйте систему в поиск карты Галактики. Постройте маршрут в игре, выберите станцию в системе и запросите стыковку. Сдайте задание на доске. Зачёт появится после записи о сдаче в журнале."
                    }
                    FlightButton {
                        visible:root.opportunities || root.technical && !!root.preview
                        text:root.technical?"Инженерная ведомость":"Инженерия в «Корабле»";onClicked:root.ledger()
                    }
                    Txt {
                        visible:!root.freeFlight && !root.history && !root.running && !root.technical
                        Layout.fillWidth:true;size:14;color:FlightTheme.muted
                        text:root.preview && root.operation==="cancel"?"Будет отменён только местный план. Миссии и цель сопровождения сохранятся.":
                            root.editing?"Можно закрепить порт первым. Затем учитываются срочность, текущая система, маршрут и число сдач. Время пути неизвестно.":
                            root.paused?"Подсказки отключены. При продолжении журнал будет проверен снова.":
                            "Сдача подтверждается игровым журналом. Цель сопровождения выбирается отдельно."
                    }
                }
            }
        }
        ColumnLayout {
            Layout.preferredWidth:root.width*.39;Layout.minimumWidth:Math.min(315,root.width*.45);Layout.fillHeight:true;spacing:7
            Txt {
                text:root.history?"ПОСЛЕДНИЕ РЕШЕНИЯ":root.freeFlight?(root.opportunities?"ЦЕЛИ":"ЭТАПЫ ПЛАНА"):root.editing && !root.preview?
                    "К ВЫБОРУ   /   "+root.chosen.length+" ИЗ "+(root.plan.options||[]).length:
                    "ЭТАПЫ ПЛАНА   /   "+root.completed+" ИЗ "+root.rows.length
                size:13;strong:true;color:FlightTheme.ink
            }
            RowLayout {
                visible:!list.selecting && !root.history;Layout.fillWidth:true;spacing:4
                Repeater {
                    model:root.rows
                    Rectangle {
                        required property var modelData
                        Layout.fillWidth:true;height:4
                        color:modelData.status==="done"?FlightTheme.good:modelData.key===root.next?.key?FlightTheme.ink:FlightTheme.edge
                        Behavior on color {ColorAnimation {duration:Theme.motion(root,true)}}
                    }
                }
            }
            ListView {
                id:list
                Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:6
                readonly property bool selecting:root.editing && !root.preview && !root.history
                model:root.history ? (root.plan.history||[]).map(h=>({decision:h,items:[]})) : root.stops
                ScrollBar.vertical:ScrollBar {}
                Txt {
                    anchors.fill:parent;visible:list.count===0;color:FlightTheme.muted
                    text:root.freeFlight?(root.opportunities?"Здесь появятся принятые курьерские задания и активные инженерные цели текущего корабля.":"Этапы появятся, когда вы примете план. Пробы и находки доступны в разделе «Исследования»."):
                         root.history?"Пока нет решений":!list.selecting?"Здесь появятся этапы выбранного плана.":"Нет активных курьерских заданий с подтверждённым типом. Остальные доступны в разделе «Все миссии»."
                }
                delegate:FlightFrame {
                    id:station
                    required property var modelData
                    required property int index
                    readonly property var stop:modelData
                    readonly property int completed:stop.items.filter(r=>r.status==="done").length
                    readonly property bool done:completed>0 && completed===stop.items.length
                    readonly property bool marked:stop.items.some(r=>list.selecting ? root.chosen.includes(r.key) : r.key===root.next?.key)
                    readonly property bool warn:stop.items.some(r=>r.status==="blocked" || r.status==="check")
                    readonly property color accent:done?FlightTheme.good:warn?FlightTheme.caution:marked?FlightTheme.ink:FlightTheme.muted
                    objectName:"planStop"+index
                    width:list.width-14;height:details.implicitHeight+20;cut:8;selected:marked
                    ColumnLayout {
                        id:details
                        anchors.left:parent.left;anchors.right:parent.right;anchors.margins:12;anchors.verticalCenter:parent.verticalCenter;spacing:5
                        RowLayout {
                            Layout.fillWidth:true;spacing:10
                            Txt {
                                text:station.stop.decision?"№"+station.stop.decision[0]:station.done?"✓":
                                     station.stop.number?String(station.stop.number).padStart(2,"0"):"?"
                                size:19;strong:true;color:station.accent;font.family:FlightTheme.digits
                            }
                            Txt {
                                Layout.fillWidth:true;strong:true;size:16;color:FlightTheme.paper
                                text:station.stop.decision?root.decisions[station.stop.decision[1]]+" · "+station.stop.decision[3]:station.stop.items[0]?.kind && station.stop.items[0].kind!=="courier"?station.stop.target.name:root.port(station.stop.target)
                            }
                            Txt {
                                visible:!list.selecting && !station.stop.decision && !root.technical
                                text:station.completed+" / "+station.stop.items.length
                                color:station.accent;strong:true
                            }
                        }
                        Txt {
                            visible:!!text;Layout.fillWidth:true;size:13;color:station.accent
                            text:station.stop.decision?[root.stamp(station.stop.decision[2]),station.stop.decision[4]].filter(Boolean).join(" · "):station.stop.basis ? (root.preview && root.editing ? "" : "При расчёте · ")+station.stop.basis : ""
                        }
                        Repeater {
                            model:station.stop.items
                            delegate:ColumnLayout {
                                id:contract
                                required property var modelData
                                readonly property var entry:modelData
                                readonly property bool picked:root.chosen.includes(entry.key)
                                readonly property bool done:entry.status==="done"
                                readonly property bool warning:entry.status==="blocked" || entry.status==="check"
                                Layout.fillWidth:true;spacing:4
                                Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                                RowLayout {
                                    Layout.fillWidth:true;spacing:10
                                    FlightButton {
                                        visible:list.selecting;selected:contract.picked
                                        text:selected?"✓":"+";hint:"Выбрать задание "+contract.entry.key
                                        objectName:"chooseContract"+contract.entry.key
                                        enabled:!root.busy && (selected || root.chosen.length<24)
                                        onClicked:root.chosen=selected?root.chosen.filter(k=>k!==contract.entry.key):root.chosen.concat([contract.entry.key])
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth:true;spacing:2
                                        Txt {
                                            Layout.fillWidth:true;size:14;color:contract.done?FlightTheme.good:FlightTheme.paper
                                            text:root.technical?(contract.done?"✓  ":"")+contract.entry.reason:(contract.done?"✓  ":"")+"№ "+contract.entry.key+"  ·  "+
                                                (contract.done?"Сдано "+root.stamp(contract.entry.evidence):
                                                    root.stamp(contract.entry.deadline||contract.entry.target?.expiry||contract.entry.expiry))
                                        }
                                        Txt {
                                            visible:!root.technical && !!text && contract.warning
                                            Layout.fillWidth:true;size:13;color:contract.warning?FlightTheme.caution:FlightTheme.bright
                                            text:contract.entry.reason||""
                                        }
                                    }
                                    FlightButton {
                                        visible:list.selecting && contract.picked && !!contract.entry.verified
                                        enabled:!root.busy
                                        selected:root.pinned===contract.entry.key
                                        text:selected?"Закреплено":"Сначала";typeSize:12
                                        hint:"Закрепить эту станцию первой"
                                        onClicked:root.pinned=selected?"":contract.entry.key
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth:true;visible:!!root.plan.status && !root.freeFlight && !root.history && (!root.opportunities || !root.active);enabled:!root.busy && !root.error
        FlightButton {
            objectName:"planConfirm";selected:true
            text:root.preview?(root.verbs[root.operation]||"Проверка"):root.editing?"Рассчитать порядок":root.paused?"Продолжить":root.active?(root.technical?"Открыть ведомость":"Изменить план"):"Новый план"
            enabled:!!root.preview || !root.editing || !!root.chosen.length
            onClicked:{
                if(root.preview)root.request("apply",root.operation)
                else if(root.editing)root.request("preview",root.active?"revise":"start")
                else if(root.paused)root.direct("resume")
                else if(!root.active)root.switchTab("options")
                else if(root.technical)root.ledger()
                else root.edit()
            }
        }
        FlightButton {
            objectName:"planPause";visible:!root.preview && !root.editing && root.active;text:"Пауза";onClicked:root.direct("pause")
        }
        Item {Layout.fillWidth:true}
        FlightButton {
            visible:!root.preview && !root.editing && (root.active || root.paused)
            text:"Отменить план";onClicked:root.request("preview","cancel")
        }
        FlightButton {
            visible:!!root.preview || root.editing && root.plan.status!=="empty";text:root.preview && root.operation==="revise"?"Оставить текущий план":"Назад"
            onClicked:if(root.preview && root.operation!=="revise"){root.preview=null;root.engineeringId=""}else root.switchTab("plan")
        }
    }
}
