import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id:root
    property var flight:({})
    readonly property var state:panel.stations.state
    readonly property var page:state.page || ({})
    readonly property var items:page.items || []
    readonly property var selected:items[choice] || ({})
    readonly property var saved:state.filters || ({})
    readonly property bool small:width<1130 || height<500
    readonly property bool busy:state.phase==="loading"
    readonly property bool online:state.access!=="off"
    readonly property bool stale:(page.limitations||[]).includes("expired_cache")
    readonly property var traders:({raw:"Сырьевой",manufactured:"Промышленный",encoded:"Закодированный"})
    readonly property var ports:({Coriolis:"Кориолис",Ocellus:"Оцеллус",Orbis:"Орбис",Outpost:"Аванпост",
        CraterPort:"Планетарный порт",CraterOutpost:"Наземный аванпост",AsteroidBase:"База в астероиде",Dodec:"Додек"})
    readonly property var services:({repair:"Ремонт",refuel:"Заправка",restock:"Боеприпасы",outfitting:"Оснащение",
        market:"Рынок",shipyard:"Верфь",technology_broker:"Техноброкер",material_trader:"Торговец материалами",
        interstellar_factors:"Межзвёздные факторы",cartographics:"Картография"})
    readonly property var errors:({busy:"Запрос Spansh уже выполняется",rate_limited:"Spansh · лимит запросов",offline:"Spansh недоступен",timeout:"Spansh не ответил вовремя",
        server_error:"Сбой Spansh",provider_rejected:"Запрос отклонён Spansh",schema_changed:"Формат ответа Spansh изменился",
        response_too_large:"Слишком большой ответ Spansh",confirm_origin:"Уточните исходную систему вручную",
        world_unsupported:"Spansh доступен только в Live",ambiguous_origin:"Неоднозначная система",unknown_origin:"Система не найдена"})
    property string shipFilter:""
    property bool atlasOpen:false
    property var initialPort:null
    property var requestedPort:null
    property string selectedGroup:""
    readonly property bool planStale:!!selectedGroup && selectedGroup!==flight.plan_group
    onPlanStaleChanged:if(planStale){
        form=""
        notice="Проверьте актуальную остановку в разделе «Миссии»"
    }
    signal portConsumed()
    property var initialAtlas:null
    signal atlasConsumed()
    signal scienceRequested(string bodyId)
    property var atlasQuery:({})
    readonly property bool atlasBusy:atlasOpen && panel.stations.atlasState.phase==="loading"
    property string shelf:""
    function browse(name) {
        atlasOpen=false
        form="";notice="";shelf=name
        panel.stations.browse(name,0,"")
    }
    function reopen(note,verify) {
        const f=note.filters
        if(f.system){showAtlas(f.system,true);return}
        shelf="";atlasOpen=false
        panel.stations.reopen(f,verify?note.key:"")
        restore()
    }
    function showAtlas(query,local=false) {
        shelf=""
        if(busy || atlasBusy) panel.stations.cancel()
        atlasQuery=query
        atlasOpen=true
        const fields=Object.assign({},query)
        delete fields.body_type;delete fields.body_id;delete fields.body_name
        panel.stations.lookup(fields,!local && online,!local)
    }
    property var equipmentFilter:null
    property string origin:""
    property string trader:"raw"
    property var wanted:[]
    property string pad:"auto"
    property string sort:"distance_ly"
    property string ly:"70"
    property string ls:"1200"
    property int choice:0
    property int compare:-1
    property bool compact:false
    property string form:""
    property string notice:""
    readonly property string currentTarget:flight.guidance?.target?.target_id || ""
    property string expectedTarget:""
    onFormChanged:if(form==="guide")expectedTarget=currentTarget
    onCurrentTargetChanged:if(form==="guide" && expectedTarget!==currentTarget){
        form="";notice="Цель изменилась. Подтвердите выбор заново.";clear.restart()
    }
    property bool ready:false
    readonly property bool external:!!state.external
    readonly property string providerNote:(errors[page.provider]||"")+(page.retry_after_s?" · повтор через "+page.retry_after_s+" с":"")
    readonly property bool canGuide:!planStale && !!flight.active && !!selected.market_id && selected.eligibility==="eligible"
    function restore(){
        const f=saved
        shipFilter=f.ship||""
        equipmentFilter=f.module||null
        trader=f.trader || (f.services?"":"raw");wanted=f.services||[]
        origin=f.origin||"";pad=f.pad||"auto";sort=f.sort||"distance_ly"
        ly=f.max_ly===undefined?"70":f.max_ly===null?"":String(f.max_ly)
        ls=f.max_ls===undefined?"1200":f.max_ls===null?"":String(f.max_ls)
    }
    Connections {
        target:panel.stations
        function onSaved(ok){
            root.notice=ok?"Станция в избранном":"Не сохранено · обновите поиск"
            clear.restart()
        }
    }
    Component.onCompleted:{
        restore();ready=true
        if(initialPort){
            requestedPort=initialPort
            origin=requestedPort.system
            shipFilter="";equipmentFilter=null;trader="";wanted=[];ly="0";ls="";pad="auto"
            portConsumed()
            run(false,"",false)
        } else if(initialAtlas){showAtlas(initialAtlas,true);atlasConsumed()}
        else if(state.phase==="idle") run(false,"",false)
    }
    onStateChanged:{
        if (!ready) return
        if(requestedPort && state.phase!=="loading"){
            const target=requestedPort
            requestedPort=null
            // The derived items binding can still hold the previous page here.
            const index=(state.page?.items||[]).findIndex(p=>String(p.market_id)===target.market && String(p.system_address)===target.address)
            selectedGroup=target.address+"/"+target.market
            if(index>=0){choice=index;compare=-1}
            else {selectedGroup="missing";notice="Проверьте "+target.station+" в игре · точного совпадения в выдаче нет"}
        }
        if(state.phase==="idle") {
            form="";notice=""
            if(shelf && !panel.stations.libraryState.phase) Qt.callLater(function(){if(root.shelf)root.browse(root.shelf)})
        }
        if(state.phase==="idle" && visible && !atlasOpen) {
            restore()
            Qt.callLater(function(){if(!root.atlasOpen && root.visible && root.state.phase==="idle") root.run(false,"",false)})
        }
        if(!atlasOpen && state.phase==="expired"){form="";return}
        if(state.phase==="loading"){choice=0;compare=-1;form="";notice=""}
    }
    onVisibleChanged:{
        if(!ready)return
        if(!atlasOpen && visible && state.phase==="idle")run(false,"",false)
        if(!visible && (busy||atlasBusy))panel.stations.cancel()
    }
    Component.onDestruction:if((busy||atlasBusy) && panel)panel.stations.cancel()
    function run(remote,cursor,remember=true){
        selectedGroup=""
        form="";notice="";choice=0;compare=-1
        const q={origin:origin.trim()||null,services:wanted,trader:trader||null,pad:pad,
            max_ly:ly===""?null:Number(ly),max_ls:ls===""?null:Number(ls),sort:sort}
        if(shipFilter)q.ship=shipFilter
        if(equipmentFilter)q.module=equipmentFilter
        panel.stations.search(q,remote,cursor||"",remember && !cursor)
    }
    function preset(code){
        equipmentFilter=null;shipFilter=""
        trader=code==="maintenance"?"":code
        wanted=code==="maintenance"?["repair","refuel"]:[]
        run(online)
    }
    function openForm(name){
        if(busy||atlasBusy)panel.stations.cancel()
        restore()
        form=name;notice=""
    }
    function pick(i){ selectedGroup="";choice=i;form="";notice="";compare=-1 }
    function copy(i,k){panel.stations.act(i,k);notice=k==="name"?"Станция скопирована":"Система скопирована";clear.restart()}
    function pair(i){
        if(items.length<2)return
        compare=i===choice?(i===0?1:0):i;form="compare"
    }
    function pads(r){
        const p=r.pads||{}
        return p.L?p.L+" L":p.M?p.M+" M":p.S?p.S+" S":"Размер неизвестен"
    }
    function moduleTitle(m){
        if(!m)return ""
        const name=m.name==="Frame Shift Drive"?"FSD":m.name
        return m["class"]+m.rating+" "+name+(m.variant?" ("+m.variant+")":"")
    }
    function match(r){
        if(r.matched_ship)return r.matched_ship.name+" · "+pads(r)
        if(r.matched_module)return moduleTitle(r.matched_module)+" · "+pads(r)
        return (traders[r.trader]||wanted.map(k=>services[k]).join(" + ")||"Станция")+" · "+pads(r)
    }
    function freshness(r){return r.freshness==="stale"?"Давний снимок":r.freshness==="recent"?"В снимке":"Дата неизвестна"}
    function stamp(t){return t && Number.isFinite(Date.parse(t))?new Date(t).toISOString().slice(0,16).replace("T"," ")+" UTC":"Дата неизвестна"}
    function why(r){
        const a=r.reasons||[]
        if(a.includes("shipyard_unknown"))return "Дата верфи неизвестна. Проверьте в игре"
        if(a.includes("shipyard_stale"))return "Снимок верфи старше 7 суток. Проверьте в игре"
        if(a.includes("outfitting_unknown"))return "Дата оснащения неизвестна. Проверьте в игре"
        if(a.includes("outfitting_stale"))return "Снимок оснащения старше 7 суток. Проверьте в игре"
        if(a.includes("pad_unknown"))return "Размер площадки требует проверки"
        if(a.includes("ship_unknown"))return "Укажите размер площадки"
        if(a.includes("check_ship"))return "Проверьте совместимость с кораблём"
        if(a.includes("check_date"))return "Сверьте сведения в игре перед вылетом"
        if(a.length)return "Дистанция не подтверждена"
        if(state.verifying)return "Станция совпала по обоим идентификаторам"
        if(r.market_id!==items[0].market_id || !firstPage)return "Подходит по выбранным условиям"
        return sort==="distance_ly"?"Ближайшая к опоре среди подходящих в выборке":"Кратчайший перелёт от звезды в выборке"
    }
    readonly property bool firstPage:!state.continuation
    function emptyText(){
        const reasons=page.limitations||[]
        if(busy)return "Ищем подходящие станции…"
        if(state.phase==="expired")return "Срок выдачи истёк. Повторите поиск."
        if(state.phase==="cancelled")return "Поиск отменён"
        if(state.phase==="unavailable")return "Не удалось получить ответ EDGPT. Повторите поиск."
        if(reasons.includes("saved_unconfirmed"))return "Нет свежего совпадения по станции и фильтрам. Повторите обычный поиск."
        if(reasons.includes("missing_origin"))return "Нет текущей системы. Укажите опору вручную."
        if(reasons.includes("ambiguous_origin"))return "Найдено несколько систем с таким названием"
        if(reasons.includes("unknown_origin"))return "Нет координат этой системы в журнале"
        if(shipFilter)return "Нет совпадений для "+shipFilter+" в снимках верфей"
        if(equipmentFilter)return "Нет подтверждённых совпадений для "+moduleTitle(equipmentFilter)+" в "+(page.source==="Journal"?"журнале":"выборке Spansh")
        return page.source==="Journal"?"Среди посещённых станций нет подтверждённых совпадений":"В выборке нет подходящих станций"
    }
    Timer { id:clear;interval:2300;onTriggered:root.notice="" }
    component LabelLine:Txt {
        maximumLineCount:1;elide:Text.ElideRight;size:root.small?13:15;color:FlightTheme.paper
    }
    component SmallButton:FlightButton {
        implicitHeight:root.small?30:34;typeSize:root.small?13:14
        leftPadding:7;rightPadding:7;implicitWidth:contentItem.implicitWidth+16
    }
    component Input:TextField {
        implicitHeight:36;color:FlightTheme.paper;placeholderTextColor:FlightTheme.muted;font.family:Theme.family;font.pixelSize:15
        selectByMouse:true;selectionColor:FlightTheme.edge
        background:Rectangle { color:FlightTheme.well;border.color:parent.activeFocus?FlightTheme.ink:FlightTheme.edge }
    }
    component Readout:ColumnLayout {
        property var port:({})
        property bool big:false
        spacing:1
        LabelLine {text:FlightTheme.number(parent.port.distance_ly," св. л.");size:parent.big?22:15;strong:true;font.family:FlightTheme.digits}
        LabelLine {text:"до системы";size:12;color:FlightTheme.muted}
        LabelLine {text:FlightTheme.number(parent.port.arrival_ls," св. с.");size:parent.big?22:15;strong:true;font.family:FlightTheme.digits}
        LabelLine {text:"от звезды прибытия";size:12;color:FlightTheme.muted}
    }
    component Card:FlightFrame {
        id:tile
        required property int position
        readonly property var port:root.items[position]||({})
        readonly property bool big:position===0 && !root.compact
        readonly property bool lead:big && !root.small
        prominent:root.choice===position;lit:tap.containsMouse
        fill:big?FlightTheme.well:FlightTheme.surface;cut:12
        objectName:"stationCard"+position
        MouseArea {id:tap;anchors.fill:parent;hoverEnabled:true;onClicked:root.pick(tile.position)}
        RowLayout {
            anchors.fill:parent;anchors.margins:tile.lead?16:10;spacing:tile.lead?20:7
            StationArt { visible:!root.compact && (tile.lead||tile.width>470);kind:tile.port.port_type||"";Layout.preferredWidth:tile.lead?tile.width*.22:68;Layout.fillHeight:true }
            ColumnLayout {
                spacing:tile.lead?5:2;Layout.fillWidth:true
                LabelLine { visible:tile.lead && !root.state.verifying && root.firstPage && tile.port.eligibility==="eligible";objectName:"stationCriterion"+tile.position;text:root.sort==="distance_ly"?"⊙  БЛИЖЕ ВСЕГО К ОПОРЕ В ВЫБОРКЕ":"⊙  БЛИЖЕ ВСЕГО К ЗВЕЗДЕ В ВЫБОРКЕ";color:FlightTheme.bright;size:13;font.letterSpacing:.8 }
                LabelLine { objectName:"stationName"+tile.position;text:tile.port.name||"";strong:true;size:tile.lead?28:root.small?17:19;Layout.fillWidth:true }
                LabelLine { text:(tile.port.system||"")+" · "+(root.ports[tile.port.port_type]||"Порт");color:FlightTheme.muted;Layout.fillWidth:true }
                LabelLine { text:root.match(tile.port)+" · "+root.freshness(tile.port);size:13;color:tile.port.eligibility==="eligible"?FlightTheme.good:FlightTheme.caution;Layout.fillWidth:true }
            }
            Readout {port:tile.port;big:tile.lead}
            GridLayout {
                columns:tile.big||root.compact||root.small?3:1;columnSpacing:3;rowSpacing:2
                SmallButton {objectName:"stationGuideIcon"+tile.position;glyph:"rocket";hint:"К сопровождению";implicitWidth:30;implicitHeight:30;enabled:tile.port.eligibility==="eligible" && !!root.flight.active;onClicked:{root.pick(tile.position);root.form="guide"}}
                SmallButton {objectName:"stationCopyIcon"+tile.position;glyph:"copy";hint:"Копировать систему";implicitWidth:30;implicitHeight:30;onClicked:root.copy(tile.position,"system")}
                SmallButton {objectName:"stationCompareIcon"+tile.position;glyph:"stack";hint:"Сравнить с выбранной";implicitWidth:30;implicitHeight:30;enabled:root.items.length>1;onClicked:root.pair(tile.position)}
            }
        }
    }
    ColumnLayout {
        anchors.fill:parent;spacing:root.small?5:9;enabled:!root.form
        RowLayout {
            Layout.fillWidth:true;spacing:7
            SmallButton {objectName:"stationSearchTab";text:"Поиск";selected:!root.atlasOpen && !root.shelf;onClicked:{
                root.shelf=""
                if(root.atlasBusy)panel.stations.cancel()
                root.atlasOpen=false;root.restore();root.form=""
                if(root.state.phase==="idle")root.run(false,"",false)
            }}
            SmallButton {objectName:"atlasTab";text:"Атлас";selected:root.atlasOpen;onClicked:if(!root.atlasOpen)root.showAtlas({})}
            SmallButton {objectName:"historyTab";text:"История";selected:root.shelf==="history";onClicked:root.browse("history")}
            SmallButton {objectName:"favoriteTab";text:"Избранное";selected:root.shelf==="favorite";onClicked:root.browse("favorite")}
            SmallButton {objectName:"stationProvider";text:root.online?(root.state.access==="mcp"?"Spansh + MCP":"Spansh"):"Только журнал";glyph:root.small?"":"database";onClicked:root.openForm("access")}
            LabelLine { Layout.fillWidth:true;color:FlightTheme.good;text:root.notice }
            LabelLine {
                visible:!root.small || !root.notice; Layout.minimumWidth:0;Layout.maximumWidth:root.width*.26; text:root.shelf||root.atlasOpen?("Система  "+(root.flight.system||"—")):(root.origin?"Опора  ":root.page.origin_mode==="last_known"?"Последняя  ":"Система  ")+(root.origin||root.page.origin||root.flight.system||"—")
                strong:true
            }
            LabelLine { objectName:"stationHull";Layout.minimumWidth:0;Layout.maximumWidth:root.width*.18; text:(root.page.ship||"Корабль неизвестен")+" · "+(root.page.ship_pad||"?");color:FlightTheme.muted }
            SmallButton {visible:!root.atlasOpen && !root.shelf;objectName:"stationOrigin";text:root.small?"Опора":"Сменить опору";onClicked:root.openForm("origin")}
        }
        Loader {
            active:root.atlasOpen;visible:active;Layout.fillWidth:true;Layout.fillHeight:true
            sourceComponent:Component { FlightAtlas { host:root } }
        }
        Loader {
            active:!!root.shelf;visible:active;Layout.fillWidth:true;Layout.fillHeight:true
            sourceComponent:Component { FlightLibrary { host:root } }
        }
        RowLayout {
            visible:!root.atlasOpen && !root.shelf
            spacing:9;Layout.fillWidth:true;Layout.fillHeight:true
            ColumnLayout {
                Layout.fillWidth:true;Layout.fillHeight:true;spacing:7
                FlightFrame {
                    objectName:"stationSearchFrame"
                    Layout.fillWidth:true;Layout.fillHeight:true
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:root.small?9:14;spacing:root.small?5:9
                        RowLayout {
                            visible:!root.small;Layout.fillWidth:true
                            LabelLine { text:"ПОИСК ПУНКТА НАЗНАЧЕНИЯ";font.letterSpacing:1.1;color:FlightTheme.bright;Layout.fillWidth:true }
                            LabelLine { text:root.page.source==="Spansh"?"SPANSH":"JOURNAL";size:12;color:FlightTheme.muted }
                        }
                        FontMetrics {
                            id:presetFont;font.family:Theme.family;font.pixelSize:root.small?13:14;font.weight:Font.DemiBold
                        }
                        GridLayout {
                            id:presets;columnSpacing:5;rowSpacing:4;Layout.fillWidth:true
                            // Fallback fonts can be much wider than Segoe UI, even on a wide screen.
                            readonly property real available:parent.width
                            readonly property bool compact:root.width<1250 || requiredWidth(false)>available
                            readonly property bool wrap:compact && requiredWidth(true)>available
                            readonly property var shortNames:({raw:"Сырьё",manufactured:"Пром.",encoded:"Данные",maintenance:"Сервис"})
                            function title(code,shorten){
                                if(shorten)return shortNames[code]
                                if(code==="maintenance")return root.width<1320?"Сервис":"Ремонт и заправка"
                                return root.traders[code]+(code==="raw" && root.width>=1320?" торговец":"")
                            }
                            function requiredWidth(shorten){
                                const labels=Object.keys(shortNames).map(k=>title(k,shorten))
                                labels.push(shorten?"Модули":"Оборудование","Корабль","Фильтры")
                                return labels.reduce((w,t)=>w+Math.ceil(presetFont.advanceWidth(t))+16,35)
                            }
                            columns:wrap?4:8
                            Repeater {
                                model:["raw","manufactured","encoded","maintenance"]
                                SmallButton {
                                    required property string modelData
                                    objectName:"preset_"+modelData
                                    hint:root.traders[modelData]||"Ремонт и заправка"
                                    text:presets.title(modelData,presets.compact)
                                    selected:root.trader===modelData || (modelData==="maintenance" && !root.trader && root.wanted.join()==="repair,refuel")
                                    onClicked:root.preset(modelData)
                                }
                            }
                            SmallButton {objectName:"preset_equipment";text:presets.compact?"Модули":"Оборудование";hint:"Корабельное оборудование";selected:!!root.equipmentFilter;onClicked:root.openForm("equipment")}
                            SmallButton {objectName:"preset_ship";text:"Корабль";hint:"Найти верфь по модели корабля";selected:!!root.shipFilter;onClicked:root.openForm("ship")}
                            Item { visible:!presets.wrap;Layout.fillWidth:true }
                            SmallButton { objectName:"stationFilters";text:"Фильтры";onClicked:root.openForm("filters") }
                        }
                        Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                        RowLayout {
                            Layout.fillWidth:true;spacing:5
                            LabelLine {
                                Layout.fillWidth:true;size:13;color:FlightTheme.muted
                                text:(root.page.total||0)+(root.small?"":" в выборке")+(root.ly?" · до "+root.ly+" св. л.":"")+(root.ls?" · "+root.ls+" св. с.":"")+" · "+(root.page.required_pad||root.pad)
                            }
                            Repeater {
                                model:["distance_ly","arrival_ls"]
                                SmallButton {
                                    required property string modelData
                                    objectName:"stationSort_"+modelData;text:modelData==="distance_ly"?"До системы":"До станции"
                                    selected:root.sort===modelData;onClicked:{root.sort=modelData;root.run(root.online)}
                                }
                            }
                            SmallButton {glyph:"file-text";hint:"Компактный список";selected:root.compact;onClicked:root.compact=!root.compact}
                            SmallButton {text:"Сравнить";enabled:root.items.length>1;onClicked:root.pair(root.choice)}
                            SmallButton {objectName:"stationRepeat";glyph:root.busy?"x":"arrows-clockwise";hint:root.busy?"Отменить":"Повторить поиск";onClicked:root.busy?panel.stations.cancel():root.run(root.online)}
                        }
                        LabelLine {
                            visible:!!root.providerNote || root.stale
                            text:root.providerNote+(root.stale?" · сохранённый снимок":root.page.source==="Journal"?" · показан журнал":"")
                            color:FlightTheme.caution;Layout.fillWidth:true
                        }
                        Flickable {
                            id:list
                            visible:root.items.length>0
                            Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                            clip:true;contentWidth:width;contentHeight:grid.implicitHeight+6;boundsBehavior:Flickable.StopAtBounds
                            ScrollBar.vertical:MarvinScrollBar {}
                            onContentHeightChanged:if(root.choice===0)contentY=0
                            GridLayout {
                                id:grid;x:3;y:3;width:list.width-12;columnSpacing:9;rowSpacing:8
                                columns:root.compact||root.small||width<915?1:2
                                Repeater {
                                    model:root.items.length
                                    Card {
                                        required property int index
                                        position:index;Layout.columnSpan:index===0?grid.columns:1
                                        Layout.fillWidth:true;Layout.preferredWidth:1;Layout.minimumWidth:0
                                        Layout.preferredHeight:lead?166:root.small||root.compact?98:120
                                    }
                                }
                                RowLayout {
                                    Layout.columnSpan:grid.columns;Layout.fillWidth:true
                                    SmallButton { visible:!!root.page.next_cursor; text:"Ещё станции";onClicked:root.run(root.external,root.page.next_cursor) }
                                    SmallButton { visible:!root.firstPage; text:"К началу";onClicked:root.run(root.external) }
                                    Item { Layout.fillWidth:true }
                                }
                            }
                        }
                        ColumnLayout {
                            visible:!root.items.length;Layout.fillWidth:true;Layout.fillHeight:true;spacing:8
                            Item {Layout.fillHeight:true}
                            Glyph {symbol:root.busy?"clock":"magnifying-glass";color:FlightTheme.ink;Layout.alignment:Qt.AlignHCenter;Layout.preferredWidth:32;Layout.preferredHeight:32}
                            Txt {objectName:"stationEmpty";text:root.emptyText();horizontalAlignment:Text.AlignHCenter;Layout.fillWidth:true;size:root.small?16:21;strong:true;color:FlightTheme.paper}
                            Txt {visible:!root.busy;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter;color:FlightTheme.muted;size:14;text:root.online?"Смените опору, проверьте фильтры или повторите поиск.":"Для внешнего поиска откройте «Только журнал» и разрешите Spansh."}
                            Item {Layout.fillHeight:true}
                        }
                    }
                }
                Button {
                    objectName:"stationGuide";Layout.fillWidth:true;implicitHeight:root.small?39:50
                    enabled:root.canGuide;hoverEnabled:true
                    background:FlightFrame {arrow:true;lit:parent.hovered;focused:parent.visualFocus}
                    contentItem:ColumnLayout {
                        spacing:0
                        LabelLine {visible:!root.small;text:"К СОПРОВОЖДЕНИЮ";color:FlightTheme.bright;size:11;font.letterSpacing:1;Layout.alignment:Qt.AlignHCenter}
                        LabelLine {
                            Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter
                            text:root.items.length?(root.canGuide?"❯❯  ":"Проверить в игре · ")+root.selected.system+" · "+root.selected.name:"Выберите подходящую станцию"
                            strong:true;size:root.small?14:17
                        }
                    }
                    onClicked:root.form="guide"
                }
            }
            FlightFrame {
                Layout.preferredWidth:root.small?Math.min(300,root.width*.316):Math.min(450,root.width*.29)
                Layout.fillHeight:true
                Flickable {
                    id:dossierScroll
                    anchors.fill:parent;anchors.margins:root.small?10:16;clip:true
                    Connections { target:root;function onSelectedChanged(){dossierScroll.contentY=0} }
                    contentWidth:width;contentHeight:dossier.implicitHeight;boundsBehavior:Flickable.StopAtBounds
                    ScrollBar.vertical:MarvinScrollBar {}
                    ColumnLayout {
                        id:dossier;width:parent.width-5;spacing:root.small?6:11
                        RowLayout {
                            Layout.fillWidth:true
                            LabelLine {text:"ДАННЫЕ НАЗНАЧЕНИЯ";font.letterSpacing:.7;size:root.small?12:14;color:FlightTheme.bright;Layout.fillWidth:true}
                            LabelLine {text:root.page.source||"EDGPT";size:12;color:FlightTheme.muted}
                        }
                        StationArt { visible:!root.small && !!root.items.length;Layout.fillWidth:true;Layout.preferredHeight:Math.min(198,root.height*.26);sky:true;kind:root.selected.port_type||"" }
                        Txt { Layout.fillWidth:true;text:root.selected.name||"Поиск станций";strong:true;size:root.small?19:26;color:FlightTheme.paper;wrapMode:Text.Wrap }
                        Txt { Layout.fillWidth:true;text:root.items.length?root.selected.system+" · "+root.ports[root.selected.port_type]:"Проверяем все условия на одной станции.";color:FlightTheme.muted;size:14 }
                        Rectangle {
                            Layout.fillWidth:true;implicitHeight:note.implicitHeight+14;color:Qt.alpha(FlightTheme.ink,.09)
                            Rectangle {color:FlightTheme.ink;width:2;height:parent.height}
                            Txt {id:note;x:10;y:7;width:parent.width-19;color:FlightTheme.bright;size:root.small?13:15
                                text:root.items.length?root.why(root.selected)+" · "+root.match(root.selected):"Световые годы — по прямой от опоры. Световые секунды — от звезды прибытия."}
                        }
                        Txt {
                            visible:!!root.selected.matched_module;objectName:"moduleObservation";Layout.fillWidth:true;size:root.small?13:15
                            color:root.selected.eligibility==="eligible"?FlightTheme.good:FlightTheme.caution
                            text:"Оснащение · "+root.stamp(root.selected.outfitting_updated_at)+"\nНаличие при покупке уточните в игре."
                        }
                        Txt {
                            objectName:"shipObservation";visible:!!root.selected.matched_ship;Layout.fillWidth:true;size:root.small?13:15
                            color:root.selected.eligibility==="eligible"?FlightTheme.good:FlightTheme.caution
                            text:"Верфь · "+root.stamp(root.selected.shipyard_updated_at)+"\nНаличие и доступ уточните в игре."
                        }
                        Flow {
                            visible:root.items.length>0;Layout.fillWidth:true;spacing:4;Layout.preferredHeight:implicitHeight
                            SmallButton {objectName:"saveStation";glyph:"station-star";hint:"Добавить станцию в избранное";onClicked:panel.stations.favorite(root.choice)}
                            SmallButton {objectName:"copySystem";text:root.small?"Система":"Копировать систему";glyph:"copy";hint:"Копировать систему";onClicked:root.copy(root.choice,"system")}
                            SmallButton {objectName:"openSystem";text:"Атлас";hint:"Открыть систему станции";onClicked:root.showAtlas({name:root.selected.system,system_address:root.selected.system_address})}
                            SmallButton {objectName:"copyStation";text:"Станция";glyph:"copy";hint:"Копировать станцию";onClicked:root.copy(root.choice,"name")}
                        }
                        Repeater {
                            model:root.items.length?[
                                ["Услуги",(root.selected.services||[]).map(k=>root.services[k]).join(", ")||"Нет сведений"],
                                ["Стыковка",root.pads(root.selected)+" · допуск сверить в игре"],
                                [root.selected.matched_module||root.selected.matched_ship?"Станция":"Снимок "+root.page.source,root.stamp(root.selected.source_time)],
                                ["Обмен",root.selected.trader && root.page.source==="Journal"?root.stamp(root.selected.trader_time):""],
                                ["Получено",root.selected.fetched_at?root.stamp(root.selected.fetched_at):""]]:[]
                            ColumnLayout {
                                required property var modelData
                                visible:!!modelData[1];Layout.fillWidth:true;spacing:4
                                Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                                Txt { Layout.fillWidth:true;text:parent.modelData[0]+"  ·  "+parent.modelData[1];color:FlightTheme.muted;size:root.small?13:14 }
                            }
                        }
                        Txt {Layout.fillWidth:true;color:FlightTheme.bright;size:13;text:root.page.source==="Spansh"?
                             (root.page.cached?"Кэш · ":"")+"Spansh · "+((root.page.limitations||[]).includes("limited_sample")?"частичная выборка, до 12 портов":"выборка по фильтрам")+(root.shipFilter?". Данные верфи указаны отдельно.":root.equipmentFilter?". Совместимость со слотами не проверена.":". Дата относится к станции."):
                             root.equipmentFilter?"Journal · только посещённые порты со снимком оснащения. Совместимость слотов не проверена.":"Journal · только известные порты. Тип торговца подтверждается обменом материалов."}
                        Txt {visible:root.page.origin_mode==="last_known";Layout.fillWidth:true;color:FlightTheme.caution;size:13;text:"Последняя позиция · "+root.stamp(root.page.origin_time)}
                    }
                }
            }
        }
    }
    // Build the editors together on first use. Subsequent forms reuse their controls.
    Loader {
        id:editors
        anchors.fill:parent;visible:!!root.form;z:10;active:false
        Connections {
            target:root
            function onFormChanged(){
                if(root.form){
                    editors.active=true
                    editors.item.begin(root.form)
                }
            }
        }
        sourceComponent:Component {
            Rectangle {
                color:"#c2070b10"
                function begin(name) {
                    manual.text=root.origin;radius.text=root.ly;arrival.text=root.ls
                    if(name==="origin")manual.forceActiveFocus()
                    if(name==="ship"){shipName.text=root.shipFilter;shipName.forceActiveFocus();shipName.selectAll()}
                    if(name==="equipment")equipment.begin()
                }
                MouseArea {anchors.fill:parent;onClicked:{root.restore();root.form=""}}
                FlightFrame {
                    anchors.centerIn:parent;prominent:true;width:Math.min(parent.width-12,740)
                    height:Math.min(parent.height-4,formArea.implicitHeight+36)
                    MouseArea {anchors.fill:parent}
                    Flickable {
                        anchors.fill:parent;anchors.margins:16;clip:true
                        id:formScroll
                        Connections { target:root;function onFormChanged(){formScroll.contentY=0} }
                        contentWidth:width;contentHeight:formArea.implicitHeight;boundsBehavior:Flickable.StopAtBounds
                        ScrollBar.vertical:MarvinScrollBar {}
                        ColumnLayout {
                            id:formArea;width:parent.width-6;spacing:root.small?6:12
                            RowLayout {
                                Layout.fillWidth:true
                                LabelLine {Layout.fillWidth:true;size:19;strong:true;color:FlightTheme.bright
                                    text:({ship:"Корабль на верфи",equipment:"Корабельное оборудование",access:"Источник данных",origin:"Исходная система",filters:"Условия поиска",compare:"Сравнение станций",guide:"Цель сопровождения"})[root.form]||""}
                                SmallButton {glyph:"x";hint:"Закрыть";onClicked:{root.restore();root.form=""}}
                            }
                            ColumnLayout {
                                visible:root.form==="origin";Layout.fillWidth:true;spacing:12
                                Txt {text:"Укажите точное название системы. Ручная опора сохранится после прыжка.";color:FlightTheme.paper;Layout.fillWidth:true}
                                Input {id:manual;objectName:"manualSystem";Layout.fillWidth:true;placeholderText:"Например, Sol";maximumLength:96;onAccepted:if(text.trim()){root.origin=text.trim();root.run(root.online)}}
                                RowLayout {
                                    SmallButton {objectName:"applyOrigin";text:"Искать отсюда";enabled:!!manual.text.trim();onClicked:{root.origin=manual.text.trim();root.run(root.online)}}
                                    SmallButton {text:"К текущей системе";onClicked:{root.origin="";root.run(root.online)}}
                                }
                            }
                            ColumnLayout {
                                visible:root.form==="access";Layout.fillWidth:true;spacing:12
                                Txt {Layout.fillWidth:true;color:FlightTheme.paper;text:"Личный режим Spansh. При поиске Marvin отправит название или ID выбранной либо текущей системы и фильтры, включая площадку, модуль или модель корабля. Имя командира и журнал остаются на ПК."}
                                Txt {Layout.fillWidth:true;color:FlightTheme.muted;text:"Вариант с MCP также разрешает клиентам с доступом к EDGPT отправлять такие запросы. Ответы хранятся в памяти до часа. Разрешение действует до отключения или остановки EDGPT. Интерфейс поиска Spansh может измениться."}
                                RowLayout {
                                    Repeater {
                                        model:["off","command","mcp"]
                                        SmallButton {
                                            required property string modelData
                                            objectName:"provider_"+modelData;selected:root.state.access===modelData
                                            text:({off:"Только журнал",command:"Разрешить в Command",mcp:"Разрешить в Command и MCP"})[modelData]
                                            onClicked:{root.form="";root.atlasOpen=false;root.shelf="";panel.stations.configure(modelData)}
                                        }
                                    }
                                }
                                Txt {Layout.fillWidth:true;color:FlightTheme.bright;text:"Выберите пресет или повторите поиск для запроса. Отключение очищает кэш Spansh."}
                            }
                            ColumnLayout {
                                visible:root.form==="ship";Layout.fillWidth:true;spacing:8
                                Txt {Layout.fillWidth:true;color:FlightTheme.muted;text:"Выберите точную модель. Площадка проверяется для вашего текущего корабля."}
                                Input {id:shipName;objectName:"shipName";Layout.fillWidth:true;maximumLength:64;placeholderText:"Модель или игровой символ"}
                                ListView {
                                    id:hulls;Layout.fillWidth:true;Layout.preferredHeight:root.small?165:260;clip:true
                                    objectName:"shipOptions"
                                    model:root.form==="ship"?panel.stations.ships(shipName.text):[]
                                    onModelChanged:if(visible)positionViewAtBeginning()
                                    ScrollBar.vertical:ScrollBar {}
                                    delegate:SmallButton {
                                        required property var modelData
                                        width:hulls.width-12;height:38;text:modelData.name
                                        objectName:"shipOption_"+modelData.code
                                        onClicked:{
                                            root.shipFilter=modelData.name;root.equipmentFilter=null;root.trader="";root.wanted=[]
                                            root.run(root.online)
                                        }
                                    }
                                    LabelLine {visible:hulls.count===0;text:"Нет такой модели в справочнике EDGPT"}
                                }
                            }
                            ColumnLayout {
                                id:equipment
                                visible:root.form==="equipment";Layout.fillWidth:true;spacing:root.small?6:10
                                property var catalog:[]
                                property int grade:6
                                property string rating:"A"
                                readonly property string term:typeName.text.trim().toLowerCase()
                                readonly property var matches:catalog.filter(function(row){
                                    const aliases=row.name==="Frame Shift Drive"?" fsd фсд рсд рамочно-сместительный двигатель":""
                                    return (row.name+" "+row.label+" "+(row.variant||"")+aliases).toLowerCase().includes(term)
                                })
                                function begin(){
                                    catalog=panel.stations.equipment()
                                    const m=root.equipmentFilter
                                    typeName.text=m?.name||""
                                    variant.text=m?.variant||""
                                    grade=m?m["class"]:6
                                    rating=m?.rating||"A"
                                    options.positionViewAtBeginning()
                                    typeName.forceActiveFocus()
                                    typeName.selectAll()
                                }
                                function choose(row){
                                    typeName.text=row.name
                                    variant.text=row.variant||""
                                    options.positionViewAtBeginning()
                                }
                                readonly property string englishName:term==="fsd"?"Frame Shift Drive":typeName.text.trim()
                                function valid(value){return /^[A-Za-z0-9][A-Za-z0-9 ./'&+()-]*$/.test(value.trim())}
                                RowLayout {
                                    Layout.fillWidth:true
                                    Input {
                                        id:typeName;objectName:"moduleName";Layout.fillWidth:true;maximumLength:80
                                        placeholderText:"Тип модуля · название на русском или английском"
                                        onTextEdited:{variant.text="";options.positionViewAtBeginning()}
                                        onAccepted:if(equipment.matches.length===1)equipment.choose(equipment.matches[0])
                                    }
                                    Input {id:variant;objectName:"moduleVariant";Layout.preferredWidth:180;maximumLength:80;placeholderText:"Вариант · SCO"}
                                }
                                ListView {
                                    id:options;Layout.fillWidth:true;Layout.preferredHeight:root.small?93:111
                                    model:equipment.matches;clip:true;boundsBehavior:Flickable.StopAtBounds
                                    ScrollBar.vertical:MarvinScrollBar {}
                                    delegate:ItemDelegate {
                                        required property var modelData
                                        objectName:"moduleOption_"+modelData.name+"_"+(modelData.variant||"")
                                        width:options.width-12;height:root.small?31:37;hoverEnabled:true
                                        readonly property bool chosen:typeName.text===modelData.name && variant.text===(modelData.variant||"")
                                        background:Rectangle {color:Qt.alpha(FlightTheme.ink,parent.chosen ? .20 : parent.hovered ? .13 : .045)}
                                        contentItem:RowLayout {
                                            LabelLine {Layout.fillWidth:true;strong:true;text:modelData.name+(modelData.variant?" ("+modelData.variant+")":"");color:FlightTheme.bright}
                                            LabelLine {Layout.maximumWidth:options.width*.57;text:modelData.label;color:FlightTheme.muted}
                                        }
                                        onClicked:equipment.choose(modelData)
                                    }
                                    Txt {visible:!options.count;anchors.centerIn:parent;width:parent.width;color:FlightTheme.muted
                                        text:"Такой подсказки нет. Для Spansh укажите точное английское название."}
                                }
                                RowLayout {
                                    LabelLine {text:"Класс";Layout.preferredWidth:88}
                                    Repeater {
                                        model:9
                                        SmallButton {required property int index;objectName:"moduleClass"+index;text:String(index)
                                            Layout.preferredWidth:root.small?42:48;selected:equipment.grade===index;onClicked:equipment.grade=index}
                                    }
                                }
                                RowLayout {
                                    LabelLine {text:"Рейтинг";Layout.preferredWidth:88}
                                    Repeater {
                                        model:["A","B","C","D","E","F","G","H","I"]
                                        SmallButton {required property string modelData;objectName:"moduleRating"+modelData;text:modelData
                                            Layout.preferredWidth:root.small?42:48;selected:equipment.rating===modelData;onClicked:equipment.rating=modelData}
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth:true
                                    Txt { Layout.fillWidth:true;size:13;color:FlightTheme.muted
                                        text:"Выберите подсказку или введите английское название. Базовая модель — без варианта." }
                                    SmallButton {
                                        objectName:"applyModule";text:"Найти "+equipment.grade+equipment.rating;glyph:"magnifying-glass"
                                        enabled:equipment.valid(typeName.text) && (!variant.text.trim() || equipment.valid(variant.text))
                                        onClicked:{
                                            root.equipmentFilter={name:equipment.englishName,"class":equipment.grade,
                                                rating:equipment.rating,variant:variant.text.trim()||null}
                                            root.shipFilter=""
                                            if(!root.saved.module){root.trader="";root.wanted=[]}
                                            root.run(root.online)
                                        }
                                    }
                                }
                            }
                            ColumnLayout {
                                visible:root.form==="filters";Layout.fillWidth:true;spacing:root.small?5:10
                                RowLayout {
                                    LabelLine {text:"Площадка"}
                                    Repeater {
                                        model:["auto","S","M","L"]
                                        SmallButton {required property string modelData;text:modelData==="auto"?"По кораблю":modelData;selected:root.pad===modelData;onClicked:root.pad=modelData}
                                    }
                                    Item {Layout.fillWidth:true}
                                    Input {id:radius;Layout.preferredWidth:86;placeholderText:"Любая";maximumLength:6;validator:IntValidator{bottom:0;top:100000}}
                                    LabelLine {text:"св. л."}
                                    Input {id:arrival;Layout.preferredWidth:94;placeholderText:"Любая";maximumLength:10;validator:IntValidator{bottom:0;top:1000000000}}
                                    LabelLine {text:"св. с."}
                                }
                                RowLayout {
                                    LabelLine {text:"Торговец"}
                                    Repeater {
                                        model:["","raw","manufactured","encoded"]
                                        SmallButton {required property string modelData;text:root.traders[modelData]||"Любой";selected:root.trader===modelData;onClicked:root.trader=modelData}
                                    }
                                }
                                LabelLine {visible:!!root.shipFilter;text:"Корабль · "+root.shipFilter;Layout.fillWidth:true;color:FlightTheme.bright}
                                LabelLine {visible:!!root.equipmentFilter;text:"Модуль · "+root.moduleTitle(root.equipmentFilter);Layout.fillWidth:true;color:FlightTheme.bright}
                                LabelLine {text:"Все отмеченные услуги на одной станции";color:FlightTheme.bright}
                                Flow {
                                    Layout.fillWidth:true;Layout.preferredHeight:implicitHeight;spacing:4
                                    Repeater {
                                        model:Object.keys(root.services)
                                        SmallButton {
                                            required property string modelData;text:root.services[modelData];selected:root.wanted.includes(modelData)
                                            onClicked:root.wanted=selected?root.wanted.filter(x=>x!==modelData):root.wanted.concat([modelData])
                                        }
                                    }
                                }
                                RowLayout {
                                    SmallButton {objectName:"applyFilters";text:"Найти станции";glyph:"magnifying-glass"
                                        enabled:(!radius.text || radius.acceptableInput && Number.isFinite(Number(radius.text))) && (!arrival.text || arrival.acceptableInput && Number.isFinite(Number(arrival.text)))
                                        onClicked:{root.ly=radius.text;root.ls=arrival.text;root.run(root.online)}}
                                    SmallButton {text:"Сбросить";onClicked:{root.pad="auto";root.wanted=[];root.trader="";root.equipmentFilter=null;radius.text="";arrival.text=""}}
                                }
                            }
                            RowLayout {
                                visible:root.form==="compare";Layout.fillWidth:true;spacing:16
                                Repeater {
                                    model:root.form==="compare"?[root.choice,root.compare]:[]
                                    ColumnLayout {
                                        required property int modelData
                                        readonly property var port:root.items[modelData]||({})
                                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:7
                                        Txt {Layout.fillWidth:true;strong:true;text:parent.port.name||"";color:FlightTheme.paper;size:18}
                                        Txt {Layout.fillWidth:true;text:parent.port.system||"";color:FlightTheme.bright}
                                        Readout {port:parent.port;big:!root.small}
                                        Txt {Layout.fillWidth:true;text:root.match(parent.port);color:FlightTheme.paper}
                                        Txt {Layout.fillWidth:true;text:parent.port.matched_ship?"Верфь · "+root.stamp(parent.port.shipyard_updated_at):parent.port.matched_module?"Оснащение · "+root.stamp(parent.port.outfitting_updated_at):root.stamp(parent.port.source_time);color:FlightTheme.muted}
                                        SmallButton {text:"Выбрать";onClicked:root.pick(parent.modelData)}
                                    }
                                }
                            }
                            ColumnLayout {
                                visible:root.form==="guide";Layout.fillWidth:true;spacing:12
                                Txt {visible:!!root.state.guideError;Layout.fillWidth:true;color:FlightTheme.caution;text:root.state.guideError||""}
                                Txt {Layout.fillWidth:true;text:(root.selected.system||"")+" · "+(root.selected.name||"");strong:true;size:22;color:FlightTheme.paper}
                                Txt {Layout.fillWidth:true;color:FlightTheme.muted;text:"Marvin скопирует название системы. Проложите маршрут в Elite Dangerous. Цель появится в HUD при включённых уведомлениях навигации. Сопровождение действует до конца сеанса."}
                                RowLayout {
                                    SmallButton {objectName:"confirmStation";text:root.currentTarget?"Заменить цель":"Подтвердить цель";enabled:root.canGuide && root.expectedTarget===root.currentTarget;glyph:"flag";onClicked:panel.stations.act(root.choice,"guide")}
                                    SmallButton {text:"Копировать систему";onClicked:root.copy(root.choice,"system")}
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
