import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id:deck
    signal atlasRequested(var query)
    Component.onDestruction:exo.deactivate()
    function closeDialog(){
        for(const dialog of [details,zoom,settings]){
            if(dialog.opened){dialog.close();return true}
        }
        return false
    }
    function known(x){return x===null || x===undefined?"—":x}
    function progressText(){
        if(session.signals_total==null && session.observed_signals!=null)
            return session.done+" / "+session.observed_signals+(session.inconsistent?" · конфликт":" · неполно")
        return session.done+" / "+known(session.signals_total)
    }
    readonly property int probeCount:session.active_here && live.count!=null ? live.count : (species.count ?? -1)
    readonly property bool measured:fresh || live.quality==="unknown_threshold"
    readonly property bool moving:Window.window?.visible && Window.window.visibility!==Window.Minimized && panel.preferences.animations
    Connections {
        target:exo
        function onNoticeChanged(){if(exo.notice)feedback.open()}
    }
    Popup {
        id:feedback
        anchors.centerIn:parent;modal:true;focus:true
        background:WindowPanel {}
        contentItem:TerminalAction {text:exo.notice;onClicked:feedback.close()}
    }
    readonly property var session:exo.snapshot
    readonly property var body:session.selected || ({})
    readonly property var species:session.current || ({})
    readonly property var live:session.active_here ? exo.telemetry : ({})
    readonly property bool compact:width<1110 || height<550
    readonly property bool micro:width<920
    readonly property int inset:compact?13:21
    readonly property int gap:compact?9:15
    readonly property var rows:exo.planets || []
    readonly property var leader:session.leader || ({})
    readonly property real maximum:Math.max(1,leader.forecast?.upper || 1)
    readonly property color ink:FlightTheme.ink
    readonly property color bright:FlightTheme.bright
    readonly property color paper:FlightTheme.paper
    readonly property color muted:FlightTheme.muted
    readonly property color good:FlightTheme.good
    readonly property color amber:FlightTheme.caution
    readonly property color edge:FlightTheme.edge
    readonly property bool ready:fresh && !!live.ready
    readonly property bool fresh:live.quality==="fresh" || live.quality==="held"
    readonly property color stateInk:species.analysed || ready ? good : live.quality==="stale" || live.quality==="missing" ? amber : ink
    readonly property string stage:(session.stage || "plan")
    property int frameIndex:0
    property string inspectedKey:""
    readonly property var image:(species.photos || [])[frameIndex] || ({})
    onSpeciesChanged:if(inspectedKey!==species.key){inspectedKey=species.key || "";frameIndex=0}
    function changeFrame(shift){const total=(species.photos || []).length;if(total>0)frameIndex=(frameIndex+shift+total)%total}
    function visits(v){return v==="seen"?"Подтверждена":v==="unknown"?"Неизвестно":"Не наблюдалась"}
    function exact(x){
        if(typeof x==="string" && /^\d+$/.test(x))return x.replace(/\B(?=(\d{3})+(?!\d))/g," ")+" CR"
        return FlightTheme.number(x," CR")
    }
    function n(x,s=""){return FlightTheme.number(x,s)}
    function money(v,m=1){
        if(!v || v.upper===null || (v.unknown && !v.upper)) return "Неизвестно"
        if(!v.upper)return "0"
        const l=(v.lower*m/1e6).toLocaleString(Qt.locale("ru_RU"),"f",2)
        const h=(v.upper*m/1e6).toLocaleString(Qt.locale("ru_RU"),"f",2)
        return l===h?h:l+"–"+h
    }
    function state(b){return b.skipped?"Пропущено":b.analysed===b.bio && b.bio?"Завершено":b.analysed?"В работе":b.previous?"Прошлый визит":b.mapped?"DSS готов":b.fss?"Только FSS":"Нет обзора"}
    function stateColor(b){return b.analysed===b.bio && b.bio?good:b.mapped?ink:muted}
    function rangeState(){
        if(species.count===null)return "Число проб неизвестно"
        if(species.state==="interrupted")return "Цикл прерван"
        if(species.analysed) return "Анализ завершён"
        if(live.quality==="analysis")return "Ожидается анализ"
        if(live.quality==="stale") return "Координаты устарели"
        if(live.quality==="unknown_threshold")return "Порог неизвестен"
        if(live.quality==="invalid" || live.quality==="missing") return "Ожидаются координаты"
        if(ready) return "Разнесение достаточно"
        if(fresh && !live.threshold) return "Порог неизвестен"
        return fresh?"Ещё отойти":"Ожидается первая проба"
    }
    function rangeNote(){
        if(species.count===null)return "Нет начала цикла. Сверьте показания в игре."
        if(species.state==="interrupted")return "Сверьте состояние проб в игре."
        if(species.analysed) return "Набор записан в экспедицию."
        if(live.quality==="analysis")return "Три пробы приняты. Ждём событие Analyse."
        if(live.quality==="held")return "Последняя фиксация в "+live.source_time.slice(11,19)+" UTC. Источник доступен."
        if(live.quality==="stale")return "Расчёт возобновится после получения свежей позиции."
        if(live.quality==="invalid" || live.quality==="missing")return "Нужны координаты игрока и всех зарегистрированных проб."
        if(ready)return "Проверьте организм игровым анализатором."
        if(live.quality==="unknown_threshold" || (fresh&&!live.threshold))return "Допуск определяет игровой анализатор."
        return fresh?"Расчёт по ближайшей из всех зарегистрированных проб.":"Расстояние появится после начала цикла."
    }
    function atlas(){atlasRequested({system_address:session.address,body_id:body.id})}
    function primary(){if(body.tracked)exo.go("search");else exo.track()}

    component Header:TerminalText {size:deck.compact?11:13;color:deck.bright;font.letterSpacing:1.05;maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap}
    component Small:TerminalText {size:deck.compact?12:14;color:deck.muted}
    component Single:Small {maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap;Layout.minimumWidth:0}
    component Digits:TerminalText {
        size:deck.compact?26:34;color:deck.paper;strong:true;font.family:FlightTheme.digits
        maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap
        fontSizeMode:Text.HorizontalFit;minimumPixelSize:13;Layout.minimumWidth:0
        activeFocusOnTab:truncated
        HoverHandler {id:digitHover}
        ToolTip.visible:truncated && (activeFocus || digitHover.hovered)
        ToolTip.text:text
    }
    component Hairline:Rectangle {Layout.fillWidth:true;implicitHeight:1;color:deck.edge;opacity:.72}
    component TerminalAction:FlightButton {typeSize:deck.compact?12:14;implicitHeight:deck.compact?31:37}
    component Primary:TerminalAction {
        selected:true
        background:FlightFrame {selected:parent.enabled;arrow:false;focused:parent.visualFocus;lit:parent.hovered;cut:8}
    }
    component WindowPanel:FlightFrame {cut:deck.compact?9:14;fill:FlightTheme.well}
    component Tag:Rectangle {
        id:tag
        property string label:""
        property color tint:deck.ink
        implicitHeight:deck.compact?21:24
        implicitWidth:caption.implicitWidth+16
        color:Qt.rgba(tint.r,tint.g,tint.b,.075);border.color:Qt.rgba(tint.r,tint.g,tint.b,.47);radius:Theme.warm?1:3
        Header {id:caption;anchors.centerIn:parent;text:tag.label;color:tag.tint;size:deck.compact?9:10;font.letterSpacing:.55}
    }
    component Screen:Rectangle {
        color:Qt.rgba(deck.ink.r*.22,deck.ink.g*.22,deck.ink.b*.22,.28)
        radius:Theme.warm?1:5
    }
    component Planet:Image {
        property string bodyId:"1"
        source:Qt.resolvedUrl("planets/"+bodyId+".webp");fillMode:Image.PreserveAspectFit;smooth:true;asynchronous:true
    }
    component BioTicks:RowLayout {
        id:ticks
        property int count:0
        property int done:0
        property color tint:deck.ink
        spacing:4
        Repeater {
            model:Math.min(10,Math.max(1,ticks.count))
            Rectangle {
                required property int index
                Layout.preferredWidth:deck.compact?10:14;Layout.preferredHeight:4
                color:index<ticks.done?deck.good:ticks.count?ticks.tint:deck.edge
                opacity:index<ticks.done?1:ticks.count?.66:.52
                radius:Theme.warm?0:1
            }
        }
    }
    component PriceLine:Item {
        id:line
        property var bodyCost:({})
        property int multiple:1
        property bool high:false
        property int metricSize:deck.compact?26:34
        implicitHeight:metric.lineBox
        Layout.minimumWidth:0
        Digits {
            id:metric
            anchors.left:parent.left;anchors.verticalCenter:parent.verticalCenter
            width:Math.max(1,parent.width-(unit.visible?unit.implicitWidth+6:0))
            text:deck.money(line.bodyCost,line.multiple)
            size:line.bodyCost?.unknown && !line.bodyCost?.upper?Math.min(17,line.metricSize):line.metricSize
            color:line.high?deck.ink:deck.paper
        }
        Header {
            id:unit
            x:Math.min(line.width-implicitWidth,metric.paintedWidth+6);anchors.bottom:metric.bottom
            anchors.bottomMargin:Math.max(1,metric.size*.12)
            text:line.bodyCost?.partial?"МЛН CR *":"МЛН CR";visible:!!line.bodyCost?.upper;size:deck.compact?9:10
        }
    }
    component PlanetButton:Button {
        id:tile
        required property var datum
        hoverEnabled:true;padding:deck.compact?6:9
        Accessible.name:datum.name+", "+deck.money(datum.forecast)+" млн кредитов, биосигналов "+deck.known(datum.bio)
        ToolTip.visible:hovered || visualFocus
        ToolTip.delay:350
        ToolTip.text:datum.name+" · "+deck.n(datum.distance," св. с.")+" · "+datum.analysed+" / "+deck.known(datum.bio)
                     +" · "+deck.money(datum.forecast)+(datum.forecast.upper?" млн CR":"")
                     +(datum.forecast.partial?" · известная часть":"")+" · First Footfall "+(datum.footfall || "—")
        onClicked:exo.selectBody(datum.id)
        background:FlightFrame {cut:7;selected:tile.datum.id===deck.body.id;lit:tile.hovered;focused:tile.visualFocus;fill:FlightTheme.well}
        contentItem:RowLayout {
            spacing:deck.compact?6:9
            Planet {bodyId:tile.datum.art;sourceSize.width:96;Layout.preferredWidth:deck.compact?33:48;Layout.preferredHeight:width}
            ColumnLayout {
                Layout.fillWidth:true;spacing:2
                Digits {text:tile.datum.name;size:deck.compact?15:19;Layout.fillWidth:true}
                Single {text:deck.compact&&tile.datum.mapped&&!tile.datum.analysed&&!tile.datum.skipped?"DSS":deck.state(tile.datum);size:deck.compact?10:12;color:deck.stateColor(tile.datum);Layout.fillWidth:true}
            }
            ColumnLayout {
                Layout.alignment:Qt.AlignVCenter;spacing:4
                Digits {text:deck.money(tile.datum.forecast);size:deck.compact?12:16;color:tile.datum.forecast.unknown?deck.amber:deck.bright;Layout.alignment:Qt.AlignRight}
                BioTicks {count:tile.datum.bio || 0;done:tile.datum.analysed;Layout.alignment:Qt.AlignRight}
                Rectangle {
                    Layout.preferredWidth:deck.compact?49:69;Layout.preferredHeight:3
                    Layout.alignment:Qt.AlignRight;color:deck.edge;opacity:.85
                    Rectangle {width:parent.width*(tile.datum.forecast.upper/deck.maximum);height:parent.height;color:deck.ink;opacity:.42}
                    Rectangle {width:parent.width*(tile.datum.forecast.lower/deck.maximum);height:parent.height;color:tile.datum.id===deck.leader.id?deck.bright:deck.ink}
                }
            }
        }
    }
    component Observatory:Canvas {
        id:canvas
        property color tint:deck.ink
        onTintChanged:requestPaint()
        onPaint:{
            const c=getContext("2d"),w=width,h=height,cx=w*.55,cy=h*.50,r=Math.min(h*.365,w*.32)
            c.reset()
            const g=c.createRadialGradient(cx,cy,1,cx,cy,Math.max(w*.65,h*.75))
            g.addColorStop(0,Theme.warm?"#382216":"#18394d");g.addColorStop(.52,Theme.warm?"#21150f":"#0c2032");g.addColorStop(1,Theme.warm?"#160f0b":"#08131f")
            c.fillStyle=g;c.fillRect(0,0,w,h)
            c.fillStyle="#cee8f7"
            for(let i=1;i<188;i++){
                c.globalAlpha=.12+((i*37)%11)*.047
                c.fillRect(w*((i*.618034)%1),h*((i*i*.73127)%1),i%19===0?2:1,1)
            }
            c.strokeStyle=tint.toString();c.lineWidth=1
            c.globalAlpha=.30;c.beginPath();c.arc(cx,cy,r*1.23,0,Math.PI*2);c.stroke()
            c.globalAlpha=.11;c.beginPath();c.arc(cx,cy,r*1.55,0,Math.PI*2);c.stroke()
            c.globalAlpha=.29;c.beginPath();c.moveTo(cx-r*1.42,cy);c.lineTo(cx+r*1.42,cy);c.moveTo(cx,cy-r*1.42);c.lineTo(cx,cy+r*1.42);c.stroke()
            c.save();c.translate(cx,cy);c.rotate(-.43);c.scale(1,.26)
            c.globalAlpha=.42;c.beginPath();c.arc(0,0,r*1.62,0,Math.PI*2);c.stroke();c.restore()
            c.globalAlpha=.46;c.translate(cx,cy);c.beginPath()
            for(let i=0;i<60;i++){
                c.moveTo(r*1.24,0);c.lineTo(r*(i%5===0?1.31:1.265),0);c.rotate(Math.PI/30)
            }
            c.stroke()
        }
    }
    component ObservedState:RowLayout {
        spacing:8
        Tag {label:deck.state(deck.body).toUpperCase();tint:deck.stateColor(deck.body)}
        Single {text:deck.n(deck.body.distance," св. с.");color:deck.bright}
    }
    component Indicator:Rectangle {
        id:track
        property real fraction:0
        property color tint:deck.ink
        property bool movable:false
        color:Qt.rgba(deck.ink.r,deck.ink.g,deck.ink.b,.14)
        implicitHeight:4
        Rectangle {
            height:parent.height;width:parent.width*Math.min(1,Math.max(0,track.fraction));color:track.tint
            Behavior on width {enabled:track.movable && deck.moving && track.visible;NumberAnimation {duration:130;easing.type:Easing.OutCubic}}
            Behavior on color {enabled:track.movable && deck.moving && track.visible;ColorAnimation {duration:140}}
        }
    }
    component Slim:RowLayout {
        property string key:""
        property string value:""
        property color tint:deck.paper
        property int pixel:deck.compact?11:13
        spacing:5
        Single {text:parent.key;size:parent.pixel;Layout.fillWidth:true}
        Single {text:parent.value;size:parent.pixel;color:parent.tint;strong:true;horizontalAlignment:Text.AlignRight}
    }
    component PhotoStage:Item {
        id:picture
        property bool isField:false
        property bool decorate:true
        Rectangle {anchors.fill:parent;color:FlightTheme.well;border.color:deck.edge}
        Image {
            id:specimen
            objectName:"terminalSpecimenPhoto"
            readonly property bool ready:status===Image.Ready
            anchors.fill:parent;anchors.margins:4
            visible:!!deck.image.file
            source:deck.image.file || "";sourceSize.width:isField?560:1050
            fillMode:Image.PreserveAspectFit;asynchronous:true;cache:true
        }
        ColumnLayout {
            anchors.centerIn:parent;spacing:5;visible:!deck.image.file || specimen.status===Image.Error
            Glyph {symbol:"crosshair";color:deck.ink;Layout.alignment:Qt.AlignHCenter;Layout.preferredWidth:31;Layout.preferredHeight:31}
            Single {text:"Фотография отсутствует";Layout.alignment:Qt.AlignHCenter}
        }
        Canvas {
            anchors.fill:parent;anchors.margins:9
            visible:picture.decorate && !!deck.image.file
            property color ink:deck.ink
            onInkChanged:requestPaint()
            onPaint:{
                const c=getContext("2d"),w=width,h=height,a=12
                c.reset();c.strokeStyle=ink.toString();c.globalAlpha=.74;c.lineWidth=1
                c.beginPath();c.moveTo(0,a);c.lineTo(0,0);c.lineTo(a,0)
                c.moveTo(w-a,0);c.lineTo(w,0);c.lineTo(w,a)
                c.moveTo(w,h-a);c.lineTo(w,h);c.lineTo(w-a,h)
                c.moveTo(a,h);c.lineTo(0,h);c.lineTo(0,h-a);c.stroke()
            }
        }
        TerminalAction {
            objectName:"terminalZoom";visible:specimen.ready && picture.decorate
            anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.margins:8
            glyph:"magnifying-glass";text:deck.compact||picture.isField?"":"Увеличить";hint:"Увеличить фотографию";typeSize:11;implicitHeight:27
            onClicked:zoom.open()
        }
    }
    component PhotoCredit:ColumnLayout {
        Layout.fillWidth:true;spacing:1
        visible:!!deck.image.file
        readonly property bool edexo:deck.image.collection==="EDEXO · Bahuckel"
        readonly property string link:'<a href="https://bahuckel.com/">Bahuckel</a>'
        TerminalText {
            objectName:"photoCredit"
            Layout.fillWidth:true;size:deck.compact?10:12;color:deck.muted
            textFormat:Text.StyledText;linkColor:deck.bright
            text:!deck.image.file?"":(deck.image.colour?(deck.image.exact?"":"Пример · ")+deck.image.colour+" · ":"")+
                 (deck.image.author || "")+" · "+(parent.edexo?"EDEXO · "+parent.link:
                  "<a href='"+deck.image.source+"'>EDAstro</a> · "+deck.image.permission)+" · © Frontier Developments plc"
            onLinkActivated:url=>Qt.openUrlExternally(url)
            HoverHandler {id:byline}
            ToolTip.delay:550
            ToolTip.visible:byline.hovered
            ToolTip.text:(deck.image.title||"")+" · "+(deck.image.source||"")+" · "+(deck.image.permission||"")
        }

    }
    component PhotoActions:RowLayout {
        Layout.fillWidth:true;spacing:5
        visible:!!deck.image.file && (deck.species.photos || []).length>1
        TerminalAction {objectName:"terminalPrevFrame";glyph:"caret-left";hint:"Предыдущая фотография";implicitHeight:deck.compact?23:27;onClicked:deck.changeFrame(-1)}
        Header {text:"СНИМОК "+(deck.frameIndex+1)+" / "+(deck.species.photos || []).length;Layout.fillWidth:true;size:deck.compact?9:10;horizontalAlignment:Text.AlignHCenter}
        TerminalAction {objectName:"terminalNextFrame";glyph:"caret-right";hint:"Следующая фотография";implicitHeight:deck.compact?23:27;onClicked:deck.changeFrame(1)}
    }
    function scanStep(){
        if(!body.signal_evidence && !body.bio)return "Выберите тело с биосигналами"
        if(body.skipped || species.skipped)return "Верните пропущенную цель"
        if(species.analysed)return "Анализ завершён"
        if(session.active_here)return "Перейдите к анализатору"
        if(!body.mapped)return "Уточните сигналы через DSS"
        if(body.landed!=="seen")return "Посадите корабль"
        if(body.foot!=="seen")return "Выйдите на поверхность"
        return "Найдите и отсканируйте организм"
    }
    function scanHint(){
        if(!body.signal_evidence && !body.bio)return body.bio===0?"На этом теле биосигналы не зарегистрированы.":"Число биосигналов неизвестно."
        if(body.skipped || species.skipped)return "Уже подтверждённые наблюдения сохранены."
        if(species.slots)return "Без определения рода · "+species.slots+". Откройте фильтры DSS в игре."
        if(species.analysed)return "Выберите другой сигнал или откройте итоги."
        if(session.active_here)return "ScanOrganic Log подтвердил вид и зарегистрировал первую пробу."
        if(!body.mapped)return body.fss && body.bio>0
                ? "Обзор FSS выявил сигналы. Картографирование DSS уточнит роды."
                : "Обзор сигналов не подтверждён. Уточните данные через DSS."
        if(body.landed!=="seen")return "Выберите район сигнала в игровом фильтре DSS. Он не указывает координаты колонии."
        if(body.foot!=="seen")return "Пешая высадка появится в Journal отдельным событием."
        return "Сверьте признаки и сделайте первую пробу генетическим пробоотборником."
    }

    ColumnLayout {
        anchors.fill:parent;spacing:deck.compact?6:11
        RowLayout {
            Layout.fillWidth:true;spacing:deck.compact?4:7
            TerminalAction {text:"Полёт";onClicked:panel.selectFlightSection("navigation")}
            TerminalAction {objectName:"terminalPlan";text:"Планеты";hint:"Обзор FSS / DSS";selected:deck.stage==="plan";onClicked:exo.go("plan")}
            TerminalAction {objectName:"terminalSearch";text:"Поиск";selected:deck.stage==="search";onClicked:exo.go("search")}
            TerminalAction {objectName:"terminalSamples";text:"Сбор";selected:deck.stage==="samples";onClicked:exo.go("samples")}
            TerminalAction {objectName:"terminalResults";text:"Итоги";selected:deck.stage==="results";onClicked:exo.go("results")}
            TerminalAction {text:"Хронология";selected:deck.stage==="history";onClicked:exo.go("history")}
            Item {Layout.fillWidth:true}
            Glyph {symbol:"planet";color:deck.bright;Layout.preferredWidth:16;Layout.preferredHeight:16}
            Single {text:deck.session.title || "";Layout.maximumWidth:deck.width*.27}
        }
        Loader {
            objectName:"terminalStage"
            Layout.fillWidth:true;Layout.fillHeight:true
            sourceComponent:deck.stage==="expedition"?expeditionPage:deck.session.mode!=="ready"?unavailable:deck.stage==="plan"?planPage:deck.stage==="search"?searchPage:deck.stage==="samples"?samplePage:resultsPage
        }
    }

    Component {
        id:expeditionPage
        FlightExpedition {
            flight:panel.flightView
            onAtlasRequested:address=>deck.atlasRequested({system_address:address})
            onResumeRequested:(bodyId,token)=>exo.openSample(bodyId,token)
        }
    }
    Component {
        id:unavailable
        WindowPanel {
            ColumnLayout {
                anchors.fill:parent;anchors.margins:deck.inset;spacing:9
                Header {text:"ОРБИТАЛЬНЫЙ ОБЗОР";Layout.fillWidth:true}
                Hairline {}
                Item {Layout.fillHeight:true}
                Glyph {symbol:deck.session.mode==="loading"?"clock":"planet";color:deck.ink;Layout.preferredWidth:40;Layout.preferredHeight:40;Layout.alignment:Qt.AlignHCenter}
                Digits {objectName:"terminalUnavailable";text:deck.session.mode==="loading"?"Чтение журнала":deck.session.mode==="error"?"Источник недоступен":"Нет данных FSS";size:deck.compact?25:38;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
                TerminalAction {visible:deck.session.mode==="error";text:"Повторить";Layout.alignment:Qt.AlignHCenter;onClicked:exo.refresh()}
                Small {text:deck.session.mode==="loading"?"Получаем наблюдения системы.":deck.session.mode==="error"?"Ожидается восстановление Journal.":"Проведите обзор FSS. После него появятся тела и число биосигналов.";Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
                Item {Layout.fillHeight:true}
            }
        }
    }

    Component {
        id:planPage
        ColumnLayout {
            spacing:deck.gap
            RowLayout {
                Layout.fillWidth:true;Layout.fillHeight:true;spacing:deck.gap
                WindowPanel {
                    Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                    Observatory {anchors.fill:parent;anchors.margins:3}
                    Planet {
                        objectName:"terminalPlanet"
                        bodyId:deck.body.art || "1";sourceSize.width:430
                        width:Math.min(parent.width*.55,parent.height*.77);height:width
                        x:parent.width*.55-width/2;y:(parent.height-height)/2
                    }
                    Column {
                        x:deck.inset;y:deck.inset;spacing:deck.compact?3:6;width:parent.width*.41
                        Header {text:"ОРБИТАЛЬНЫЙ ОБЗОР";width:parent.width}
                        Digits {text:deck.body.name || "";width:parent.width;size:deck.compact?41:64}
                        Single {text:deck.body.kind || "";width:parent.width;color:deck.bright}
                        Single {text:deck.n(deck.body.distance," св. с.");width:parent.width}
                    }
                    Column {
                        anchors.right:parent.right;anchors.rightMargin:deck.inset;anchors.top:parent.top;anchors.topMargin:deck.inset;spacing:2
                        Header {text:"ОБЗОР FSS"}
                        Digits {text:deck.known(deck.session.body_count)+" / "+deck.known(deck.session.total);size:deck.compact?22:32;color:deck.bright}
                    }
                    RowLayout {
                        anchors.left:parent.left;anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.margins:deck.inset;spacing:7
                        Tag {label:deck.state(deck.body).toUpperCase();tint:deck.stateColor(deck.body)}
                        Item {Layout.fillWidth:true}
                        Header {text:"ИЛЛЮСТРАЦИЯ ТЕЛА";size:9;color:deck.muted}
                    }
                }
                WindowPanel {
                    Layout.preferredWidth:Math.max(269,deck.width*(deck.compact?.37:.32));Layout.fillHeight:true
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?4:8
                        RowLayout {
                            Layout.fillWidth:true;spacing:4
                            Header {text:"ПОТЕНЦИАЛ ТЕЛА · БАЗА";Layout.fillWidth:true}
                            Tag {visible:deck.body.id===deck.leader.id;label:deck.compact?"ЛИДЕР":"МАКСИМУМ В СИСТЕМЕ";tint:deck.ink}
                        }
                        PriceLine {bodyCost:deck.body.forecast;high:true;metricSize:deck.compact?32:51;Layout.fillWidth:true}
                        Slim {key:"Условно ×5";value:deck.money(deck.body.forecast,5)+(deck.body.forecast?.upper?" млн CR":"");Layout.fillWidth:true}
                        Hairline {}
                        RowLayout {
                            Layout.fillWidth:true;spacing:6
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:1
                                Header {text:"БИОСИГНАЛЫ";Layout.fillWidth:true}
                                Digits {text:String(deck.known(deck.body.bio));size:deck.compact?24:36;Layout.fillWidth:true}
                            }
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:1
                                Header {text:"АНАЛИЗЫ";Layout.fillWidth:true}
                                Digits {text:(deck.body.analysed || 0)+" / "+deck.known(deck.body.bio);size:deck.compact?23:36;Layout.fillWidth:true;color:deck.body.analysed?deck.good:deck.paper}
                            }
                            BioTicks {count:deck.body.bio || 0;done:deck.body.analysed || 0}
                        }
                        Slim {key:"Посадка корабля";value:deck.visits(deck.body.landed);tint:deck.body.landed==="seen"?deck.good:deck.muted;Layout.fillWidth:true}
                        Slim {key:"Высадка пешком";value:deck.visits(deck.body.foot);tint:deck.body.foot==="seen"?deck.good:deck.muted;Layout.fillWidth:true}
                        Slim {visible:!deck.compact;key:"Глобальный First Footfall";value:deck.body.footfall || "—";Layout.fillWidth:true}
                        Item {Layout.fillHeight:true;Layout.minimumHeight:1}
                        Primary {objectName:"terminalTrack";text:deck.body.skipped?"Вернуть тело":deck.body.tracked?"К организмам":"Выбрать целью";glyph:"crosshair";enabled:(deck.body.signal_evidence || deck.body.bio>0) && deck.body.landable!==false;Layout.fillWidth:true;onClicked:deck.body.skipped?exo.skipBody():deck.primary()}
                    }
                }
            }
            Screen {
                Layout.fillWidth:true;Layout.preferredHeight:deck.compact?42:54
                RowLayout {
                    anchors.fill:parent;anchors.leftMargin:9;anchors.rightMargin:9;spacing:12
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1.8;spacing:1
                        Header {text:"ОСТАЛОСЬ В СИСТЕМЕ · БАЗА";Layout.fillWidth:true}
                        PriceLine {bodyCost:deck.session.forecast;metricSize:deck.compact?16:21;Layout.fillWidth:true}
                    }
                    Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;Layout.topMargin:6;Layout.bottomMargin:6;color:deck.edge}
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1.5;spacing:1
                        Header {text:"УСЛОВНЫЙ СЦЕНАРИЙ ×5";Layout.fillWidth:true}
                        PriceLine {bodyCost:deck.session.forecast;multiple:5;metricSize:deck.compact?16:21;Layout.fillWidth:true}
                    }
                    Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;Layout.topMargin:6;Layout.bottomMargin:6;color:deck.edge}
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1.2;spacing:3
                        Header {text:"ВИДЫ  "+deck.progressText();Layout.fillWidth:true}
                        Indicator {Layout.fillWidth:true;fraction:deck.session.progress || 0;tint:deck.good}
                        Single {visible:!deck.compact;text:deck.session.surveyed+" тел с DSS";size:11;Layout.fillWidth:true}
                    }
                    Single {visible:deck.session.forecast?.unknown>0;text:"Без цены "+deck.session.forecast.unknown;size:deck.compact?10:12;color:deck.amber;Layout.maximumWidth:113}
                }
            }
            RowLayout {
                Layout.fillWidth:true;spacing:4
                Header {text:deck.session.all?"ВСЕ ТЕЛА":"БИОЦЕЛИ";Layout.fillWidth:true}
                Single {text:deck.rows.length+" тел";size:11;visible:!deck.micro}
                TerminalAction {text:"Дистанция";objectName:"terminalSortDistance";selected:deck.session.sort==="distance";typeSize:deck.compact?11:13;onClicked:exo.order("distance")}
                TerminalAction {text:"Выручка";objectName:"terminalSortMoney";selected:deck.session.sort==="price";typeSize:deck.compact?11:13;onClicked:exo.order("price")}
                TerminalAction {text:"Прогресс";objectName:"terminalSortProgress";selected:deck.session.sort==="progress";typeSize:deck.compact?11:13;onClicked:exo.order("progress")}
                TerminalAction {text:deck.session.all?"Биоцели":"Все тела";hint:"Фильтр тел";selected:deck.session.all;typeSize:deck.compact?11:13;onClicked:exo.filter()}
                TerminalAction {text:deck.body.skipped?"Вернуть":"Пропустить";typeSize:deck.compact?11:13;enabled:(deck.body.signal_evidence || deck.body.bio>0) && deck.body.landable!==false;onClicked:exo.skipBody()}
                TerminalAction {objectName:"terminalAtlas";text:"В атлас";glyph:"planet";typeSize:deck.compact?11:13;onClicked:deck.atlas()}
                TerminalAction {glyph:"caret-left";hint:"Предыдущие цели";enabled:!belt.atXBeginning;onClicked:belt.contentX=Math.max(0,belt.contentX-belt.width*.76)}
                TerminalAction {glyph:"caret-right";hint:"Следующие цели";enabled:!belt.atXEnd;onClicked:belt.contentX=Math.min(Math.max(0,belt.contentWidth-belt.width),belt.contentX+belt.width*.76)}
            }
            ListView {
                id:belt;objectName:"terminalPlanetBelt"
                function reveal(){
                    const i=deck.rows.findIndex(b=>b.id===deck.body.id)
                    if(i>=0)positionViewAtIndex(i,ListView.Contain)
                }
                Component.onCompleted:Qt.callLater(reveal)
                Connections {target:exo;function onReveal(){Qt.callLater(belt.reveal)}}
                Keys.onLeftPressed:if(currentIndex>0)exo.selectBody(deck.rows[currentIndex-1].id)
                Keys.onRightPressed:if(currentIndex+1<count)exo.selectBody(deck.rows[currentIndex+1].id)
                currentIndex:deck.rows.findIndex(b=>b.id===deck.body.id)
                onCurrentIndexChanged:Qt.callLater(reveal)
                highlightMoveDuration:0
                Layout.fillWidth:true;Layout.preferredHeight:deck.compact?58:77
                orientation:ListView.Horizontal;spacing:6;clip:true;model:deck.rows
                cacheBuffer:140
                boundsBehavior:Flickable.StopAtBounds
                ScrollBar.horizontal:MarvinScrollBar {policy:belt.contentWidth>belt.width?ScrollBar.AlwaysOn:ScrollBar.AlwaysOff}
                delegate:PlanetButton {
                    required property var modelData
                    datum:modelData;objectName:"terminalBody"+datum.id
                    width:Math.max(deck.compact?168:216,(belt.width-24)/5);height:belt.height-(belt.contentWidth>belt.width?8:0)
                }
            }
        }
    }

    Component {
        id:searchPage
        RowLayout {
            spacing:deck.gap
            WindowPanel {
                Layout.preferredWidth:Math.max(228,deck.width*(deck.compact?.31:.28));Layout.fillHeight:true
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?5:9
                    RowLayout {
                        Layout.fillWidth:true
                        Header {text:"БИОЛОГИЧЕСКИЕ СИГНАЛЫ";Layout.fillWidth:true}
                        Tag {objectName:"terminalSurveySource";label:deck.body.mapped?"DSS":deck.body.fss?"FSS":"—";tint:deck.body.mapped?deck.good:deck.ink}
                    }
                    Slim {key:deck.body.name || "";value:deck.known(deck.body.bio)+" сигналов";Layout.fillWidth:true}
                    Hairline {}
                    ListView {
                        id:signalList
                        Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:5
                        model:deck.session.signals || []
                        boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
                        delegate:Button {
                            id:signal
                            required property var modelData
                            objectName:"terminalSignal"+modelData.group
                            width:signalList.width-3;height:deck.compact?62:78;padding:deck.compact?5:8;hoverEnabled:true
                            Accessible.name:modelData.name
                            onClicked:exo.selectSpecies(modelData.key)
                            background:Screen {
                                color:signal.modelData.group===deck.species.group?Qt.rgba(deck.ink.r,deck.ink.g,deck.ink.b,.14):Qt.rgba(deck.ink.r,deck.ink.g,deck.ink.b,signal.hovered?.10:.047)
                                Rectangle {width:2;height:parent.height;color:signal.modelData.confirmed?deck.good:deck.ink;opacity:signal.modelData.group===deck.species.group?1:.33}
                            }
                            contentItem:RowLayout {
                                spacing:deck.compact?5:8
                                Item {
                                    Layout.preferredWidth:deck.compact?38:56;Layout.preferredHeight:deck.compact?35:48
                                    Rectangle {anchors.fill:parent;color:FlightTheme.well;border.color:deck.edge}
                                    Image {anchors.fill:parent;anchors.margins:2;source:signal.modelData.photos?.[0]?.file || "";sourceSize.width:120;fillMode:Image.PreserveAspectCrop;asynchronous:true;visible:!!source.toString()}
                                    Glyph {anchors.centerIn:parent;symbol:"pulse";color:deck.ink;visible:!signal.modelData.photos?.[0]?.file}
                                }
                                ColumnLayout {
                                    Layout.fillWidth:true;spacing:1
                                    Single {text:(signal.modelData.possible?"Вариант ":"Сигнал ")+signal.modelData.group+" · "+(signal.modelData.skipped?"пропущен":signal.modelData.analysed?"завершён":signal.modelData.confirmed?"подтверждён":signal.modelData.unidentified?"вид неизвестен":"кандидат");size:deck.compact?9:10;color:signal.modelData.confirmed?deck.good:deck.muted;Layout.fillWidth:true}
                                    Digits {text:signal.modelData.confirmed?signal.modelData.name:(signal.modelData.genus_name || signal.modelData.name);size:deck.compact?13:18;Layout.fillWidth:true}
                                    Single {text:signal.modelData.alternates.length?String(signal.modelData.alternates.length+1)+" кандидата":typeof signal.modelData.base_cr==="number"?deck.exact(signal.modelData.base_cr):"Цена неизвестна";size:deck.compact?10:12;color:deck.bright;Layout.fillWidth:true}
                                }
                            }
                        }
                    }
                    Hairline {}
                    RowLayout {
                        Layout.fillWidth:true;spacing:5
                        TerminalAction {text:"В атлас";glyph:"planet";onClicked:deck.atlas()}
                        TerminalAction {text:deck.body.skipped?"Вернуть тело":"Пропустить тело";enabled:(deck.body.signal_evidence || deck.body.bio>0) && deck.body.landable!==false;onClicked:exo.skipBody()}
                    }
                }
            }
            WindowPanel {
                Layout.fillWidth:true;Layout.fillHeight:true
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?5:9
                    RowLayout {
                        Layout.fillWidth:true
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:1
                            Header {text:"НАУЧНЫЙ СКАНЕР  /  "+deck.body.name;Layout.fillWidth:true}
                            Digits {objectName:"scienceSpecies";text:deck.species.name || "Вид не выбран";size:deck.compact?20:32;Layout.fillWidth:true}
                        }
                        Tag {visible:!!deck.species.key;label:deck.species.confirmed?"ВИД ПОДТВЕРЖДЁН":deck.species.unidentified?"ВИД НЕИЗВЕСТЕН":"КАНДИДАТ";tint:deck.species.confirmed?deck.good:deck.amber}
                    }
                    Hairline {}
                    RowLayout {
                        Layout.fillWidth:true;Layout.fillHeight:true;spacing:deck.gap
                        ColumnLayout {
                            Layout.fillWidth:true;Layout.preferredWidth:1.55;Layout.fillHeight:true;spacing:4
                            PhotoStage {Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:60}
                            PhotoActions {}
                            PhotoCredit {}
                        }
                        Flickable {
                            id:speciesFacts
                            Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1
                            clip:true;contentWidth:width;contentHeight:facts.implicitHeight
                            boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
                            ColumnLayout {
                                id:facts;width:speciesFacts.width-3;spacing:deck.compact?4:7
                                Header {text:"ПРИЗНАКИ";Layout.fillWidth:true}
                                Small {text:deck.species.appearance || "Признаки не уточнены";color:deck.paper;strong:true;Layout.fillWidth:true}
                                Header {text:"УСЛОВИЯ ПОИСКА";Layout.fillWidth:true}
                                Small {text:deck.species.habitat || "Условия неизвестны";Layout.fillWidth:true}
                                Hairline {}
                                Header {text:"ЗА ПОЛНЫЙ АНАЛИЗ · БАЗА";Layout.fillWidth:true}
                                Digits {text:typeof deck.species.base_cr==="number"?deck.exact(deck.species.base_cr):"Цена неизвестна";size:deck.compact?18:25;color:typeof deck.species.base_cr==="number"?deck.ink:deck.amber;Layout.fillWidth:true}
                                Slim {key:"Условно ×5";value:typeof deck.species.base_cr==="number"?deck.exact(deck.species.base_cr*5):"Неизвестно";Layout.fillWidth:true}
                                Slim {key:"Разнесение проб";value:typeof deck.species.distance_m==="number"?deck.n(deck.species.distance_m," м"):"Неизвестно";Layout.fillWidth:true}
                                Repeater {
                                    model:deck.species.alternates || []
                                    TerminalAction {
                                        required property var modelData
                                        text:modelData.name;glyph:"caret-right";hint:"Другой кандидат того же сигнала";Layout.fillWidth:true
                                        onClicked:{deck.frameIndex=0;exo.selectSpecies(modelData.key)}
                                    }
                                }
                            }
                        }
                    }
                    Hairline {}
                    Screen {
                        Layout.fillWidth:true;implicitHeight:nextAction.implicitHeight+(deck.compact?12:18)
                        Rectangle {width:2;height:parent.height;color:deck.ink}
                        RowLayout {
                            id:nextAction;anchors.left:parent.left;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;anchors.leftMargin:8;anchors.rightMargin:5;spacing:6
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:2
                                Single {objectName:"terminalScanStep";text:deck.scanStep();strong:true;color:deck.bright;size:deck.compact?13:18;Layout.fillWidth:true}
                                Small {text:deck.scanHint();size:deck.compact?10:12;Layout.fillWidth:true}
                            }
                            Primary {
                                objectName:"terminalOpenField"
                                visible:deck.session.active || deck.body.foot==="seen" || deck.species.analysed || deck.body.skipped || deck.species.skipped
                                text:deck.body.skipped||deck.species.skipped?"Вернуть":deck.species.analysed?"К итогам":deck.session.active&&!deck.session.active_here?"К активному сбору":"К анализатору"
                                onClicked:{
                                    if(deck.body.skipped)exo.skipBody()
                                    else if(deck.species.skipped)exo.skipGenus()
                                    else if(deck.species.analysed)exo.go("results")
                                    else if(deck.session.active&&!deck.session.active_here)exo.resume()
                                    else exo.go("samples")
                                }
                            }
                            TerminalAction {objectName:"sampleGenus";text:"Пропустить род";visible:deck.species.can_mark!==false && !!deck.species.key&&!deck.species.skipped&&!deck.species.analysed;onClicked:exo.skipGenus()}
                        }
                    }
                }
            }
        }
    }

    component SeparationDial:Item {
        id:gauge
        property real ratio:deck.fresh ? deck.live.fraction : 0
        property color tint:deck.stateInk
        Behavior on ratio {enabled:deck.fresh && deck.moving && gauge.visible;NumberAnimation {duration:150;easing.type:Easing.Linear}}
        Behavior on tint {enabled:deck.moving && gauge.visible;ColorAnimation {duration:140}}
        onRatioChanged:if(gauge.visible)face.requestPaint()
        onTintChanged:if(gauge.visible)face.requestPaint()
        onVisibleChanged:if(visible)face.requestPaint()
        Canvas {
            id:face;anchors.fill:parent
            onPaint:{
                const c=getContext("2d"),r=Math.min(width,height)*.417,start=Math.PI*.77,span=Math.PI*1.46
                c.reset();c.translate(width/2,height/2)
                const glow=c.createRadialGradient(0,0,r*.17,0,0,r*1.16)
                glow.addColorStop(0,Theme.warm?"#321e10":"#12324b");glow.addColorStop(.79,Theme.warm?"#21150d":"#0c1e2d");glow.addColorStop(1,"transparent")
                c.fillStyle=glow;c.beginPath();c.arc(0,0,r*1.15,0,2*Math.PI);c.fill()
                c.lineWidth=Math.max(2,r*.07);c.strokeStyle=deck.edge.toString();c.beginPath();c.arc(0,0,r*.85,start,start+span);c.stroke()
                if(gauge.ratio>0){c.strokeStyle=gauge.tint.toString();c.beginPath();c.arc(0,0,r*.85,start,start+span*gauge.ratio);c.stroke()}
                c.strokeStyle=gauge.tint.toString();c.lineWidth=1.2;c.globalAlpha=.74;c.rotate(start);c.beginPath()
                for(let i=0;i<=60;i++){
                    c.moveTo(r*1.025,0);c.lineTo(r*(i%10===0?.91:i%5===0?.95:.976),0);c.rotate(span/60)
                }
                c.stroke()
            }
        }
        ColumnLayout {
            anchors.centerIn:parent;width:Math.min(parent.width*.82,parent.height*.73);spacing:deck.compact?1:4
            Header {text:deck.ready?"РАЗНЕСЕНИЕ":"ОСТАЛОСЬ ОТОЙТИ";size:deck.compact?9:12;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
            Digits {objectName:"terminalRemaining";text:deck.species.analysed?"✓":deck.ready?"✓":deck.fresh && typeof deck.live.remaining==="number"?deck.n(deck.live.remaining," м"):"—";size:Math.min(deck.compact?53:83,gauge.height*.23);color:gauge.tint;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
            Header {objectName:"terminalDistance";text:deck.measured?deck.n(deck.live.nearest," м")+(deck.live.threshold?" / "+deck.n(deck.live.threshold," м"):""):deck.live.threshold?"ПОРОГ "+deck.n(deck.live.threshold," м"):"";Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter;size:deck.compact?10:13}
        }
    }
    component SampleReadings:ColumnLayout {
        spacing:deck.compact?4:8
        RowLayout {
            Layout.fillWidth:true;spacing:4
            ColumnLayout {
                Layout.fillWidth:true;spacing:1
                Header {text:"ОБРАЗЦЫ";Layout.fillWidth:true}
                Digits {objectName:"terminalSampleCount";text:(deck.probeCount<0?"—":deck.probeCount)+" / 3";size:deck.compact?39:60;color:deck.species.analysed?deck.good:deck.bright;Layout.fillWidth:true}
            }
            RowLayout {
                spacing:deck.compact?4:7
                Repeater {
                    model:3
                    Rectangle {
                        required property int index
                        readonly property bool registered:index<deck.probeCount
                        width:deck.compact?14:20;height:width
                        Layout.preferredWidth:width;Layout.preferredHeight:height
                        radius:width/2;color:registered?deck.good:FlightTheme.well;border.color:registered?deck.good:deck.edge
                        Accessible.name:"Проба "+(index+1)+(registered?" зарегистрирована":" ожидается")
                        Rectangle {anchors.centerIn:parent;width:parent.width*.33;height:width;radius:width/2;color:parent.registered?FlightTheme.well:deck.edge}
                    }
                }
            }
        }
        Hairline {}
        Repeater {
            model:3
            ColumnLayout {
                id:sample
                required property int index
                readonly property bool present:typeof deck.live.distances?.[index]==="number"
                readonly property real scale:Math.max(deck.live.threshold || 0,...(deck.live.distances || [0]),1)
                readonly property bool closest:deck.live.closest===index
                Layout.fillWidth:true;spacing:2
                Slim {key:"Проба "+(sample.index+1)+(sample.closest?" · ближайшая":"");value:sample.present?deck.n(deck.live.distances[sample.index]," м"):"—";tint:sample.closest?deck.stateInk:deck.paper;Layout.fillWidth:true}
                Item {
                    Layout.fillWidth:true;Layout.preferredHeight:deck.compact?5:8
                    Indicator {anchors.fill:parent;fraction:sample.present?(deck.live.distances[sample.index]/sample.scale):0;tint:sample.closest?deck.stateInk:deck.ink;movable:deck.fresh}
                    Rectangle {visible:sample.present && !!deck.live.threshold;x:Math.min(parent.width-1,parent.width*deck.live.threshold/sample.scale);width:1;height:parent.height;color:deck.paper;opacity:.73}
                }
            }
        }
        Small {text:"Риска на шкалах показывает порог.";visible:deck.fresh && !!deck.live.threshold;size:deck.compact?9:11;Layout.fillWidth:true}
    }
    Component {
        id:samplePage
        RowLayout {
            spacing:deck.gap
            WindowPanel {
                Layout.fillWidth:true;Layout.fillHeight:true
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?5:10
                    RowLayout {
                        Layout.fillWidth:true;spacing:6
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:1
                            Header {text:"ПОЛЕВОЙ АНАЛИЗАТОР  /  "+deck.body.name;Layout.fillWidth:true}
                            Digits {objectName:"scienceSpecies";text:deck.species.name || "Вид не выбран";size:deck.compact?20:31;Layout.fillWidth:true}
                        }
                        Tag {visible:!!deck.species.key;label:deck.species.confirmed?"ПОДТВЕРЖДЁН":"КАНДИДАТ";tint:deck.species.confirmed?deck.good:deck.amber}
                    }
                    Hairline {}
                    RowLayout {
                        Layout.fillWidth:true;Layout.fillHeight:true;spacing:deck.gap
                        SeparationDial {objectName:"terminalDial";Layout.fillWidth:true;Layout.fillHeight:true;Layout.preferredWidth:1.45;Layout.minimumHeight:80}
                        Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;color:deck.edge;opacity:.72}
                        SampleReadings {Layout.fillWidth:true;Layout.preferredWidth:1}
                    }
                    Screen {
                        Layout.fillWidth:true;implicitHeight:fieldStatus.implicitHeight+(deck.compact?12:18)
                        Rectangle {width:2;height:parent.height;color:deck.stateInk}
                        ColumnLayout {
                            id:fieldStatus;anchors.left:parent.left;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;anchors.leftMargin:8;anchors.rightMargin:5;spacing:2
                            RowLayout {
                                Layout.fillWidth:true;spacing:5
                                Single {objectName:"terminalFieldState";text:deck.rangeState();strong:true;color:deck.stateInk;size:deck.compact?14:18;Layout.fillWidth:true}
                                Header {visible:!!deck.live.transport;text:(deck.live.transport || "").toUpperCase();size:deck.compact?9:11;color:deck.muted}
                            }
                            Small {objectName:"terminalLast";visible:!deck.measured && !!deck.live.last && deck.live.quality!=="analysis";text:visible?"Последнее · "+deck.n(deck.live.last.value," м")+"  /  "+new Date(deck.live.last.utc).toISOString().slice(11,19)+" UTC":"";color:deck.amber;size:deck.compact?10:12;Layout.fillWidth:true}
                            Small {text:deck.rangeNote();size:deck.compact?10:13;Layout.fillWidth:true}
                        }
                    }
                }
            }
            WindowPanel {
                Layout.preferredWidth:Math.max(251,deck.width*(deck.compact?.33:.31));Layout.fillHeight:true
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?4:8
                    Header {text:"ПОЛЕВАЯ КАРТОЧКА";Layout.fillWidth:true}
                    PhotoStage {Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:65;isField:true}
                    PhotoActions {}
                    PhotoCredit {}
                    Hairline {}
                    Small {text:deck.species.appearance || "Признаки не уточнены";color:deck.paper;strong:true;Layout.fillWidth:true;size:deck.compact?11:14}
                    Small {text:deck.species.habitat || "Условия неизвестны";Layout.fillWidth:true;size:deck.compact?10:13}
                    Slim {key:"Цена набора";value:typeof deck.species.base_cr==="number"?deck.exact(deck.species.base_cr):"Неизвестно";tint:deck.ink;Layout.fillWidth:true}
                    RowLayout {
                        Layout.fillWidth:true;spacing:5
                        Primary {objectName:"terminalFieldNext";text:deck.species.analysed?"К итогам":"К поиску";Layout.fillWidth:true;onClicked:exo.go(deck.species.analysed?"results":"search")}
                        TerminalAction {objectName:"terminalHudSettings";text:"HUD";glyph:"gear-six";onClicked:settings.open()}
                    }
                }
            }
        }
    }

    component ExpeditionRing:Item {
        id:ring
        Canvas {
            anchors.fill:parent
            property real progress:deck.session.progress || 0
            property color ink:deck.good
            onProgressChanged:requestPaint()
            onInkChanged:requestPaint()
            onPaint:{
                const c=getContext("2d"),r=Math.min(width,height)*.41,a=-Math.PI*.5
                c.reset();c.translate(width/2,height/2)
                c.lineWidth=Math.max(2,r*.16);c.strokeStyle=deck.edge.toString();c.beginPath();c.arc(0,0,r,a,a+Math.PI*2);c.stroke()
                if(progress>0){c.strokeStyle=ink.toString();c.beginPath();c.arc(0,0,r,a,a+Math.PI*2*progress);c.stroke()}
                c.globalAlpha=.72;c.strokeStyle=ink.toString();c.lineWidth=1;c.beginPath()
                for(let i=0;i<42;i++){c.moveTo(r*1.18,0);c.lineTo(r*(i%7===0?1.25:1.215),0);c.rotate(Math.PI*2/42)}
                c.stroke()
            }
        }
        ColumnLayout {
            anchors.centerIn:parent;width:Math.min(ring.width,ring.height)*.68;spacing:1
            Digits {text:deck.session.progress==null?"—":Math.round(deck.session.progress*100)+"%";size:deck.compact?23:35;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter;color:deck.good}
            Header {text:"ИССЛЕДОВАНО";size:deck.compact?8:10;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
        }
    }
    Component {
        id:resultsPage
        ColumnLayout {
            spacing:deck.gap
            WindowPanel {
                Layout.fillWidth:true;Layout.preferredHeight:deck.compact?88:119
                RowLayout {
                    anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?7:13
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:2
                        Header {text:deck.session.sold_unknown || deck.session.coverage==="partial"?"ЗАРАБОТАНО · ИЗВЕСТНО":"ФАКТИЧЕСКИ ЗАРАБОТАНО";Layout.fillWidth:true}
                        Digits {objectName:"terminalProfit";text:deck.exact(deck.session.sold);size:deck.compact?22:34;color:deck.good;Layout.fillWidth:true}
                        Single {text:"Бонус в продажах "+deck.exact(deck.session.bonus);Layout.fillWidth:true;size:deck.compact?9:12}
                    }
                    Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;color:deck.edge;opacity:.7}
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:2
                        Header {text:deck.session.aboard_unknown || deck.session.coverage==="partial"?"НА БОРТУ · ИЗВЕСТНО":"БИОДАННЫЕ НА БОРТУ";Layout.fillWidth:true}
                        Digits {objectName:"terminalAboard";text:deck.exact(deck.session.aboard);size:deck.compact?22:34;color:deck.bright;Layout.fillWidth:true}
                        Single {text:deck.session.aboard_count+" завершённых · базовая цена"+(deck.session.aboard_unknown?" · без цены "+deck.session.aboard_unknown:"");Layout.fillWidth:true;size:deck.compact?9:12}
                    }
                    Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;color:deck.edge;opacity:.7}
                    ColumnLayout {
                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:2
                        Header {text:deck.session.forecast_address?"ОСТАТОК В СИСТЕМЕ":"ОСТАВШИЙСЯ ПОТЕНЦИАЛ";Layout.fillWidth:true}
                        PriceLine {bodyCost:deck.session.forecast;high:true;metricSize:deck.compact?19:31;Layout.fillWidth:true}
                        Single {text:"×5 условно · "+deck.money(deck.session.forecast,5)+(deck.session.forecast?.upper?" млн CR":"");Layout.fillWidth:true;size:deck.compact?9:12}
                    }
                }
            }
            RowLayout {
                Layout.fillWidth:true;Layout.fillHeight:true;spacing:deck.gap
                WindowPanel {
                    Layout.fillWidth:true;Layout.fillHeight:true
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?5:9
                        RowLayout {
                            Layout.fillWidth:true;spacing:3
                            Header {text:deck.session.results==="journal" || deck.stage==="history"?"ХРОНОЛОГИЯ":"ЭКСПЕДИЦИЯ";Layout.fillWidth:true}
                            TerminalAction {text:"Наборы";objectName:"terminalSetsFilter";selected:deck.session.results==="sets" && deck.stage!=="history";onClicked:exo.resultFilter("sets")}
                            TerminalAction {text:"Продажи";objectName:"terminalSalesFilter";selected:deck.session.results==="sales" && deck.stage!=="history";onClicked:exo.resultFilter("sales")}
                            TerminalAction {text:"Журнал";objectName:"terminalJournalFilter";selected:deck.session.results==="journal" || deck.stage==="history";onClicked:exo.resultFilter("journal")}
                        }
                        Hairline {}
                        ListView {
                            id:records;objectName:"terminalLedger"
                            footer:TerminalAction {text:"Ещё записи";visible:!!deck.session.has_more;height:visible?implicitHeight:0;onClicked:exo.more()}
                            Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:4
                            model:deck.session.results==="journal" || deck.stage==="history"?(deck.session.trace || []):(deck.session.sets || []).filter(r=>deck.session.results==="sales"?r.sold:!r.sold)
                            boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
                            delegate:Screen {
                                id:entry
                                activeFocusOnTab:true
                                Keys.onReturnPressed:details.inspect(modelData)
                                TapHandler {onTapped:details.inspect(entry.modelData)}
                                required property var modelData
                                width:records.width-3;height:deck.compact?42:55
                                color:Qt.rgba(deck.ink.r,deck.ink.g,deck.ink.b,.052)
                                RowLayout {
                                    anchors.fill:parent;anchors.margins:deck.compact?5:8;spacing:deck.compact?5:9
                                    Glyph {symbol:entry.modelData.event?"clock":entry.modelData.analysed?"check-circle":"pulse";color:entry.modelData.analysed?deck.good:deck.ink;Layout.preferredWidth:16;Layout.preferredHeight:16}
                                    ColumnLayout {
                                        Layout.fillWidth:true;spacing:1
                                        Single {text:entry.modelData.name || entry.modelData.label;size:deck.compact?12:15;strong:true;color:deck.paper;Layout.fillWidth:true}
                                        Single {text:entry.modelData.body+"  ·  "+(entry.modelData.event || (entry.modelData.uncertain?"Статус не подтверждён":entry.modelData.sold?"Продано":entry.modelData.analysed?"На борту":"Пробы "+deck.known(entry.modelData.count)+" / 3"));size:deck.compact?10:12;Layout.fillWidth:true}
                                    }
                                    ColumnLayout {
                                        visible:!entry.modelData.event;spacing:0
                                        Digits {text:entry.modelData.sold?deck.exact(entry.modelData.payout):entry.modelData.analysed?(typeof entry.modelData.base==="number"?deck.exact(entry.modelData.base):"Цена неизвестна"):"—";size:deck.compact?15:19;color:entry.modelData.sold?deck.good:deck.bright;Layout.alignment:Qt.AlignRight}
                                        Single {text:entry.modelData.sold?"Бонус "+deck.exact(entry.modelData.bonus):entry.modelData.analysed?"Базовая цена":"Ожидает анализа";size:10;Layout.alignment:Qt.AlignRight}
                                    }
                                    Single {visible:!!entry.modelData.event;text:(entry.modelData.utc || "")+" UTC";size:deck.compact?9:11;color:deck.muted}
                                }
                            }
                            Small {anchors.centerIn:parent;text:"Записей пока нет";visible:records.count===0}
                        }
                        Hairline {visible:deck.stage!=="history" && deck.session.results!=="journal" && (deck.session.trace || []).length>0}
                        ColumnLayout {
                            visible:deck.stage!=="history" && deck.session.results!=="journal" && (deck.session.trace || []).length>0
                            Layout.fillWidth:true;spacing:3
                            RowLayout {
                                Layout.fillWidth:true
                                Header {text:"ПОСЛЕДНИЕ НАБЛЮДЕНИЯ";Layout.fillWidth:true}
                                TerminalAction {text:"Хронология";glyph:"clock";implicitHeight:deck.compact?23:27;onClicked:exo.go("history")}
                            }
                            Repeater {
                                model:(deck.session.trace || []).slice(0,deck.compact?2:4)
                                RowLayout {
                                    required property var modelData
                                    Layout.fillWidth:true;spacing:5
                                    Rectangle {Layout.preferredWidth:5;Layout.preferredHeight:5;radius:2.5;color:modelData.event==="Analyse"?deck.good:deck.ink}
                                    Single {text:modelData.body+"  ·  "+modelData.label;size:deck.compact?10:12;Layout.fillWidth:true}
                                    Header {text:modelData.utc || "";size:9;color:deck.muted}
                                }
                            }
                        }
                        Hairline {}
                        RowLayout {
                            Layout.fillWidth:true;spacing:5
                            TerminalAction {text:"К планетам";glyph:"planet";onClicked:exo.go("plan")}
                            TerminalAction {text:"Продолжить сбор";glyph:"pulse";visible:deck.session.active;onClicked:exo.resume()}
                            TerminalAction {objectName:"expeditionTab";text:"Экспедиции";glyph:"planet";onClicked:exo.go("expedition")}
                        }
                    }
                }
                WindowPanel {
                    Layout.preferredWidth:Math.max(235,deck.width*(deck.compact?.32:.30));Layout.fillHeight:true
                    ColumnLayout {
                        anchors.fill:parent;anchors.margins:deck.inset;spacing:deck.compact?5:8
                        Header {text:deck.session.forecast_address?(deck.session.trip?"ПРОГРЕСС ЭКСПЕДИЦИИ":"ПРОГРЕСС В АРХИВЕ"):"ПРОГРЕСС ИССЛЕДОВАНИЯ";Layout.fillWidth:true}
                        ExpeditionRing {objectName:"terminalRing";Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:60;Layout.maximumHeight:deck.compact?82:153}
                        Slim {key:"Завершённые виды";value:deck.progressText();tint:deck.good;Layout.fillWidth:true}
                        Slim {key:"Тела с картой DSS";value:String(deck.session.surveyed);Layout.fillWidth:true}
                        Slim {key:"Планеты с анализами";value:String(deck.session.payout_bodies);Layout.fillWidth:true}
                        Hairline {}
                        Header {text:"НЕЗАВЕРШЁННЫЙ СБОР";Layout.fillWidth:true}
                        Digits {text:deck.session.partial_count+" наб.  ·  "+deck.known(deck.session.partial_samples)+" проб";size:deck.compact?18:26;Layout.fillWidth:true}
                        Small {text:"Пробы входят в стоимость набора после Analyse.";size:deck.compact?10:12;Layout.fillWidth:true}
                        Small {visible:deck.session.forecast?.unknown>0;text:"Прогноз не включает цены "+deck.session.forecast.unknown+" неопознанных сигналов.";size:deck.compact?10:12;color:deck.amber;Layout.fillWidth:true}
                        Item {Layout.fillHeight:true;Layout.minimumHeight:0}
                    }
                }
            }
        }
    }

    Popup {
        id:details
        property var row:({})
        function inspect(record){row=record;open()}
        anchors.centerIn:parent;modal:true;focus:true;padding:14;width:Math.min(deck.width-32,470)
        background:WindowPanel {}
        contentItem:ColumnLayout {
            Header {text:"ЗАПИСЬ JOURNAL"}
            Small {Layout.fillWidth:true;text:details.row.name || details.row.label || ""}
            Small {Layout.fillWidth:true;text:(details.row.body||"—")+" · "+(details.row.utc||"—")}
            Small {Layout.fillWidth:true;visible:!!details.row.sold;text:"База "+deck.exact(details.row.value)+" · бонус "+deck.exact(details.row.bonus)}
            Small {Layout.fillWidth:true;visible:!!details.row.sold;text:details.row.attribution==="unique_match"?"Набор установлен":"Привязка к находке не подтверждена"}
            Small {Layout.fillWidth:true;visible:!!details.row.market_id;text:details.row.station || ("Рынок "+details.row.market_id)}
            Small {Layout.fillWidth:true;text:"Запись "+(details.row.key || "—")}
            TerminalAction {text:"Закрыть";onClicked:details.close()}
        }
    }

    Popup {
        id:zoom
        onClosed:deck.forceActiveFocus()
        objectName:"terminalPhotoDialog"
        parent:Overlay.overlay;anchors.centerIn:parent
        width:Math.min(parent?.width-40 || 800,1000);height:Math.min(parent?.height-40 || 570,690)
        modal:true;focus:true;padding:14
        background:FlightFrame {cut:13;prominent:true;fill:FlightTheme.well}
        contentItem:ColumnLayout {
            spacing:7
            RowLayout {
                Layout.fillWidth:true
                Digits {text:deck.species.name || "";size:21;Layout.fillWidth:true}
                Txt {
                    objectName:"photoThanks"
                    visible:deck.image.collection==="EDEXO · Bahuckel"
                    Layout.preferredWidth:zoom.width*.56;size:deck.compact?10:11;color:deck.muted
                    textFormat:Text.StyledText;linkColor:deck.bright
                    text:"Особая благодарность <a href=\"https://bahuckel.com/\">Bahuckel</a> (CMDR Falrenica) за предоставленные фотографии и вклад в развитие Marvin EDGPT"
                    onLinkActivated:url=>Qt.openUrlExternally(url)
                }
                TerminalAction {text:"Закрыть";glyph:"caret-left";onClicked:zoom.close()}
            }
            PhotoStage {Layout.fillWidth:true;Layout.fillHeight:true;decorate:false}
            PhotoActions {}
            PhotoCredit {}
        }
    }
    component PreferenceCheck:CheckBox {
        id:control
        implicitHeight:26
        palette.windowText:deck.paper
        indicator:Rectangle {
            x:control.leftPadding;y:(control.height-height)/2;width:16;height:16;radius:2;color:FlightTheme.well;border.color:deck.edge
            Glyph {anchors.fill:parent;anchors.margins:2;symbol:"check";visible:control.checked;color:deck.ink}
        }
        contentItem:Single {text:control.text;color:deck.paper;leftPadding:22;verticalAlignment:Text.AlignVCenter}
    }
    component PreferenceSlider:Slider {
        id:control
        snapMode:Slider.SnapAlways
        implicitHeight:24
        background:Rectangle {
            x:control.leftPadding;y:control.topPadding+(control.availableHeight-height)/2;width:control.availableWidth;height:4
            color:deck.edge
            Rectangle {width:control.visualPosition*parent.width;height:parent.height;color:deck.ink}
        }
        handle:Rectangle {
            x:control.leftPadding+control.visualPosition*(control.availableWidth-width);y:control.topPadding+(control.availableHeight-height)/2
            width:13;height:13;radius:height/2;color:deck.ink;border.color:deck.paper
        }
    }
    Popup {
        id:settings
        objectName:"terminalSettingsDialog"
        parent:Overlay.overlay;anchors.centerIn:parent
        width:Math.min(420,parent?.width-35 || 420);height:332
        modal:true;focus:true;padding:14
        background:FlightFrame {cut:13;prominent:true;fill:FlightTheme.well}
        onOpened:{
            automatic.checked=exo.hudSettings.enabled
            magnification.value=exo.hudSettings.scale
            transparency.value=exo.hudSettings.opacity
            positionChoice.currentIndex=Math.max(0,positionChoice.find(exo.hudSettings.corner))
            signalSound.checked=exo.hudSettings.sound
        }
        contentItem:ColumnLayout {
            spacing:7
            Digits {text:"Настройки игрового HUD";size:22;Layout.fillWidth:true}
            Hairline {}
            PreferenceCheck {id:automatic;text:"Показывать при активном сборе"}
            RowLayout {
                Layout.fillWidth:true
                Single {text:"Масштаб";Layout.preferredWidth:93}
                PreferenceSlider {objectName:"terminalHudScale";id:magnification;from:75;to:150;stepSize:5;Layout.fillWidth:true}
                Single {text:Math.round(magnification.value)+"%";Layout.preferredWidth:38}
            }
            RowLayout {
                Layout.fillWidth:true
                Single {text:"Фон HUD";Layout.preferredWidth:93}
                PreferenceSlider {objectName:"terminalHudOpacity";id:transparency;from:45;to:100;stepSize:5;Layout.fillWidth:true}
                Single {text:Math.round(transparency.value)+"%";Layout.preferredWidth:38}
            }
            RowLayout {
                Layout.fillWidth:true
                Single {text:"Положение";Layout.preferredWidth:93}
                ComboBox {id:positionChoice;Layout.fillWidth:true;palette.button:FlightTheme.well;palette.base:FlightTheme.well;palette.text:deck.paper;palette.buttonText:deck.paper;model:["Слева сверху","Справа сверху","Слева снизу","Справа снизу"]}
            }
            PreferenceCheck {id:signalSound;text:"Звук при достижении порога"}
            Item {Layout.fillHeight:true}
            RowLayout {
                Layout.fillWidth:true;spacing:6
                TerminalAction {text:"Отмена";onClicked:settings.close()}
                Primary {objectName:"terminalHudApply";text:"Применить";Layout.fillWidth:true;onClicked:{exo.applyHud(automatic.checked,magnification.value,transparency.value,positionChoice.currentText,signalSound.checked);settings.close()}}
            }
        }
    }
}
