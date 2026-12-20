import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id:root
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
    readonly property string source:flight.active ? [flight.context,flight.plan_cursor||flight.journal_key,flight.plan_group||"",flight.route?.geometry_revision||"",flight.plan_key||"",flight.plan_revision||0].join("/") : ""
    readonly property bool busy:!!ticket
    readonly property bool active:plan.status==="active"
    readonly property bool paused:plan.status==="paused"
    readonly property var rows:preview ? preview.rows : plan.rows||[]
    readonly property var next:rows.find(r=>r.status!=="done")
    readonly property var verbs:({start:"Принять план",revise:"Принять изменения",pause:"Отложить",resume:"Продолжить",cancel:"Отменить план"})
    readonly property var stages:({active:"В работе",paused:"На паузе",completed:"Все сдачи подтверждены",cancelled:"Отменён",empty:"Выберите контракты"})
    readonly property var decisions:({start:"План принят",revise:"Изменён состав или порядок",pause:"Пауза",resume:"Возобновление",cancel:"Отмена плана"})
    spacing:10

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
                model:root.history ? root.plan.history||[] : selecting ? root.plan.options||[] : root.rows
                ScrollBar.vertical:ScrollBar {}
                Txt {
                    anchors.fill:parent;visible:list.count===0;color:FlightTheme.muted
                    text:"Нет активных курьерских заданий с подтверждённым типом. Остальные доступны в разделе «Все миссии»."
                }
                delegate:FlightFrame {
                    id:itemRow
                    required property var modelData
                    required property int index
                    readonly property var entry:modelData||({})
                    readonly property var target:entry.target||entry
                    readonly property bool marked:list.selecting ? root.chosen.includes(entry.key) : !!entry.key && entry.key===root.next?.key
                    readonly property bool done:entry.status==="done"
                    readonly property bool warning:entry.status==="blocked" || entry.status==="check"
                    readonly property color accent:done?FlightTheme.good:warning?FlightTheme.caution:marked?FlightTheme.ink:FlightTheme.muted
                    width:list.width-14;height:details.implicitHeight+22;cut:8;selected:marked;lit:selectButton.hovered
                    RowLayout {
                        id:details
                        anchors.left:parent.left;anchors.right:parent.right;anchors.margins:12;anchors.verticalCenter:parent.verticalCenter;spacing:12
                        FlightButton {
                            id:selectButton;visible:list.selecting;selected:itemRow.marked
                            text:itemRow.marked?"✓":"+";hint:"Выбрать задание "+(itemRow.entry.key||"")
                            objectName:"chooseContract"+itemRow.index
                            enabled:!root.busy && (itemRow.marked || root.chosen.length<24)
                            onClicked:root.chosen=itemRow.marked?root.chosen.filter(k=>k!==itemRow.entry.key):root.chosen.concat([itemRow.entry.key])
                        }
                        Txt {
                            visible:!list.selecting;text:root.history?"№"+itemRow.entry[0]:itemRow.done?"✓":String(itemRow.index+1).padStart(2,"0")
                            size:20;strong:true;color:itemRow.accent;font.family:FlightTheme.digits
                        }
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:3
                            Txt {
                                Layout.fillWidth:true;strong:true;size:16;color:FlightTheme.paper
                                text:root.history?root.decisions[itemRow.entry[1]]||"":root.port(itemRow.target)
                            }
                            Txt {
                                Layout.fillWidth:true;size:13;color:FlightTheme.muted
                                text:root.history?root.stamp(itemRow.entry[2]):"№ "+itemRow.entry.key+"  ·  "+
                                    (itemRow.done?"Сдано "+root.stamp(itemRow.entry.evidence):
                                     root.stamp(itemRow.entry.deadline||itemRow.target.expiry))
                            }
                            Txt {
                                visible:!!itemRow.entry.reason;Layout.fillWidth:true;size:14;color:itemRow.accent
                                text:itemRow.entry.reason||""
                            }
                        }
                        FlightButton {
                            visible:list.selecting && itemRow.marked && !!itemRow.entry.verified
                            enabled:!root.busy
                            selected:root.pinned===itemRow.entry.key
                            text:selected?"Закреплено":"Сначала";typeSize:12
                            hint:"Закрепить эту станцию первой"
                            onClicked:root.pinned=selected?"":itemRow.entry.key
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
                            root.editing?"Сначала закреплённый порт, затем срочные задания (до 15 мин), текущая станция и системы по маршруту. При равных условиях объединяем сдачи. Время пути неизвестно.":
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
            visible:!root.preview && !root.editing && root.active;text:"Отложить";onClicked:root.request("preview","pause")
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
