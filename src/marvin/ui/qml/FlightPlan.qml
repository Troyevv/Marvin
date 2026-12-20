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
    property bool history:false
    property bool ready:false
    property string requested:""
    readonly property string source:flight.active ? [flight.context,flight.plan_cursor||flight.journal_key,flight.plan_group||"",flight.route?.revision||"",flight.route?.status||"",flight.route?.jump_index||0,flight.plan_key||"",flight.plan_revision||0].join("/") : ""
    readonly property bool busy:!!ticket
    readonly property bool active:plan.status==="active"
    readonly property bool paused:plan.status==="paused"
    readonly property var rows:preview ? preview.rows : plan.rows||[]
    readonly property var next:rows.find(r=>r.status!=="done")
    readonly property var verbs:({start:"Принять план",revise:"Принять изменения",pause:"Отложить",resume:"Продолжить",cancel:"Отменить план"})
    readonly property var stages:({active:"В работе",paused:"На паузе",completed:"Все сдачи подтверждены",cancelled:"Отменён",empty:"Выберите контракты"})
    readonly property var decisions:({start:"План принят",revise:"Изменён состав или порядок",pause:"Пауза",resume:"Возобновление",cancel:"Отмена плана"})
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
        for(const stop of groups)if(stop.id)stop.number=++number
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
        if(args.selection?.includes(pinned))args.pinned=pinned
        if(mode==="apply"){args.key=preview.key;args.digest=preview.digest}
        ticket=panel.planRequest(mode,args)
    }
    function edit(){
        editing=true;history=false;preview=null;pinned=active?plan.pinned||"":""
        chosen=active?rows.filter(r=>r.status!=="done" && plan.options.some(o=>o.key===r.key)).map(r=>r.key):[]
    }
    function reset(){
        plan={};chosen=[];pinned="";ticket="";editing=false;preview=null;history=false;error=""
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
                if(root.action==="apply")root.editing=false
                root.preview=null
                root.reload()
                return
            }
            if(data.error){
                root.error=data.error
                root.preview=null
                return
            }
            if(root.action==="overview"){
                if(data.context!==root.flight.context){root.reset();return}
                root.plan=data
                root.preview=null
                root.chosen=root.chosen.filter(k=>data.options.some(o=>o.key===k))
                if(!data.options.some(o=>o.key===root.pinned && o.verified))root.pinned=""
                if(!root.active && !root.paused && data.status==="empty")root.editing=true
            } else root.preview=data
        }
    }

    RowLayout {
        Layout.fillWidth:true
        Txt {text:"Курьерские задания";strong:true;size:22;color:FlightTheme.paper;Layout.fillWidth:true}
        FlightButton {text:"Все миссии";onClicked:panel.openFlightSectionDetail("missions")}
        FlightButton {text:"История";visible:!!root.plan.revision && !root.preview;selected:root.history;onClicked:root.history=!root.history}
        FlightButton {text:"Обновить";enabled:!!root.source && !root.busy;onClicked:root.reload()}
    }
    Txt {
        visible:!root.source || !!root.error
        text:root.error || "Дождитесь подтверждения игровой сессии"
        Layout.fillWidth:true;color:FlightTheme.caution
    }
    RowLayout {
        visible:!!root.plan.status
        Layout.fillHeight:true;Layout.fillWidth:true;spacing:16
        ColumnLayout {
            Layout.fillWidth:true;Layout.fillHeight:true;spacing:7
            Txt {
                text:root.history?"ПОСЛЕДНИЕ РЕШЕНИЯ":root.editing && !root.preview?
                    "К ВЫБОРУ   /   "+root.chosen.length+" ИЗ "+(root.plan.options||[]).length:
                    "ПОРЯДОК СДАЧИ   /   "+root.rows.filter(r=>r.status==="done").length+" ИЗ "+root.rows.length
                size:13;strong:true;color:FlightTheme.ink
            }
            ListView {
                id:list
                Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:6
                readonly property bool selecting:root.editing && !root.preview && !root.history
                model:root.history ? (root.plan.history||[]).map(h=>({decision:h,items:[]})) : root.stops
                ScrollBar.vertical:ScrollBar {}
                Txt {
                    anchors.fill:parent;visible:list.count===0;color:FlightTheme.muted
                    text:"Нет активных курьерских заданий с подтверждённым типом. Остальные доступны в разделе «Все миссии»."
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
                                text:station.stop.decision?root.decisions[station.stop.decision[1]]:root.port(station.stop.target)
                            }
                            Txt {
                                visible:!list.selecting
                                text:station.stop.decision?root.stamp(station.stop.decision[2]):station.completed+" / "+station.stop.items.length
                                color:station.accent;strong:true
                            }
                        }
                        Txt {
                            visible:!!text;Layout.fillWidth:true;size:13;color:station.accent
                            text:station.stop.basis ? (root.preview && root.editing ? "" : "При расчёте · ")+station.stop.basis : ""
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
                                            text:(contract.done?"✓  ":"")+"№ "+contract.entry.key+"  ·  "+
                                                (contract.done?"Сдано "+root.stamp(contract.entry.evidence):
                                                    root.stamp(contract.entry.deadline||contract.entry.target?.expiry||contract.entry.expiry))
                                        }
                                        Txt {
                                            visible:!!text && contract.warning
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
        FlightFrame {
            Layout.preferredWidth:Math.min(390,root.width*.40);Layout.fillHeight:true
            fill:FlightTheme.well;prominent:true
            Flickable {
                anchors.fill:parent;anchors.margins:15;clip:true
                contentWidth:width;contentHeight:summary.implicitHeight
                ScrollBar.vertical:ScrollBar {}
                ColumnLayout {
                    id:summary;width:parent.width-10;spacing:13
                    Txt {
                        Layout.fillWidth:true;size:14;color:FlightTheme.ink;strong:true
                        text:root.preview?"ПРОВЕРКА  /  "+root.verbs[root.operation]:
                            (root.stages[root.plan.status]||"")+(root.plan.revision?"   ·   Редакция "+root.plan.revision:"")
                    }
                    ColumnLayout {
                        visible:!root.history && root.totals.count>0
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
                        visible:!!root.next && (!root.editing || !!root.preview) && root.plan.status!=="cancelled"
                        Layout.fillWidth:true;strong:true;size:21;color:FlightTheme.paper
                        text:root.next?root.port(root.next.target):""
                    }
                    Txt {
                        visible:!!root.next && (!root.editing || !!root.preview)
                        text:root.next?root.next.reason:"";Layout.fillWidth:true;color:FlightTheme.bright
                    }
                    Txt {
                        readonly property int count:root.next?.group?root.rows.filter(r=>r.group===root.next.group && r.status==="pending").length:0
                        visible:count>1 && (!root.editing || !!root.preview)
                        Layout.fillWidth:true;color:FlightTheme.good;text:"Заданий в этом порту · "+count
                    }
                    Txt {
                        visible:root.editing && !!root.preview && !!root.pinned && root.chosen.includes(root.pinned)
                        text:"Закреплена остановка задания № "+root.pinned
                        Layout.fillWidth:true;color:FlightTheme.ink
                    }
                    Txt {
                        visible:!!root.next && !!root.next.group && !!root.flight.guidance?.target &&
                            String(root.flight.guidance.target.market_id)!==root.next.group.split("/")[1]
                        text:"Сейчас сопровождение ведёт к другой станции. Проверьте цель перед вылетом."
                        Layout.fillWidth:true;color:FlightTheme.caution
                    }
                    FlightButton {
                        objectName:"planDestination";text:"Назначение";glyph:"flag"
                        visible:root.active && !root.preview && !root.editing && root.next?.status==="pending" && !!root.next.group
                        enabled:!root.busy && !root.error
                        onClicked:{
                            const ids=root.next.group.split("/")
                            root.destination({system:root.next.target.system,station:root.next.target.station,address:ids[0],market:ids[1]})
                        }
                    }
                    Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                    Txt {
                        Layout.fillWidth:true;size:14;color:FlightTheme.muted
                        text:root.preview && root.operation==="cancel"?"Будет отменён только местный план. Миссии и цель сопровождения сохранятся.":
                            root.editing?"Сначала закреплённый порт. Среди срочных сдач приоритет у текущего порта, затем у ближайшего срока. Далее учитываются система, маршрут и число сдач. Время пути неизвестно.":
                            root.paused?"Подсказки отключены. Перед продолжением проверьте оставшиеся задания.":
                            "Сдача подтверждается игровым журналом. Изменить порядок можно после проверки нового плана. Цель сопровождения выбирается отдельно."
                    }
                    Txt {
                        visible:!!root.preview && root.operation==="revise"
                        Layout.fillWidth:true;color:FlightTheme.caution
                        text:"Проверьте состав. Вне плана останется заданий: "+(root.plan.rows||[]).filter(r=>!root.rows.some(p=>p.key===r.key)).length
                    }
                }
            }
        }
    }
    RowLayout {
        Layout.fillWidth:true;visible:!!root.plan.status && !root.history;enabled:!root.busy && !root.error
        FlightButton {
            objectName:"planConfirm";selected:true
            text:root.preview?root.verbs[root.operation]:root.editing?"Рассчитать порядок":root.paused?"Проверить и продолжить":root.active?"Изменить план":"Новый план"
            enabled:!root.editing || !!root.chosen.length
            onClicked:{
                if(root.preview)root.request("apply",root.operation)
                else if(root.editing)root.request("preview",root.active?"revise":"start")
                else if(root.paused)root.request("preview","resume")
                else root.edit()
            }
        }
        FlightButton {
            objectName:"planPause";visible:!root.preview && !root.editing && root.active;text:"Отложить";onClicked:root.request("preview","pause")
        }
        Item {Layout.fillWidth:true}
        FlightButton {
            visible:!root.preview && !root.editing && (root.active || root.paused)
            text:"Отменить план";onClicked:root.request("preview","cancel")
        }
        FlightButton {
            visible:!!root.preview || root.editing && root.plan.status!=="empty";text:"Назад"
            onClicked:if(root.preview)root.preview=null;else root.editing=false
        }
    }
}
