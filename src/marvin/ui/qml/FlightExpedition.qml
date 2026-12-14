import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id:root
    required property var flight
    signal atlasRequested(string address)
    signal resumeRequested(string bodyId, string token)
    readonly property bool small:width<1160 || height<490
    readonly property int pad:small?9:15
    readonly property var page:panel.stations.expeditionState || ({})
    readonly property var summary:page.summary || ({})
    readonly property var trip:page.trip || ({})
    readonly property var stop:page.stop || ({})
    readonly property var sample:summary.resume || ({})
    readonly property var research:flight.science || ({})
    readonly property bool archived:!!trip.ended
    readonly property bool busy:page.phase==="loading"
    readonly property bool error:page.phase==="unavailable" || page.phase==="error"
    readonly property string updateKey:(flight.context||"")+"/"+(flight.journal_key||"")
    readonly property bool local:!!stop.address && stop.address===research.system_address
    readonly property bool resume:!!sample.species && sample.address===stop.address && local &&
        !archived && (research.bodies||[]).some(b=>b.body_id===sample.body_id)
    property double nowMs:Date.now()
    Timer {
        running:root.visible && !!root.trip.id && !root.archived
        interval:1000;repeat:true;triggeredOnStart:true
        onTriggered:root.nowMs=Date.now()
    }
    readonly property int elapsed:!trip.id?0:archived?trip.duration_s:
        Math.max(0,Math.floor((nowMs-Date.parse(trip.started))/1000))
    property bool ready:false
    property bool dirty:false
    property string dialog:""
    property string owner:""
    property string tab:"stops"
    property string entry:""
    property string chosen:""
    property int offset:0
    readonly property var tabs:({archive:qsTranslate("FlightExpedition", "EXPEDITION ARCHIVE"),samples:qsTranslate("FlightExpedition", "BIOLOGICAL DATA ON BOARD · ENTIRE PROFILE"),
        sales:qsTranslate("FlightExpedition", "SALES"),events:qsTranslate("FlightExpedition", "STOP TIMELINE"),bodies:qsTranslate("FlightExpedition", "BODIES AND FINDINGS")})
    readonly property var labels:({Location:qsTranslate("FlightExpedition", "Location"),FSDJump:qsTranslate("FlightExpedition", "Hyperspace jump"),CarrierJump:qsTranslate("FlightExpedition", "Fleet Carrier jump"),
        Docked:qsTranslate("FlightExpedition", "Docking"),Touchdown:qsTranslate("FlightExpedition", "Landing"),Scan:qsTranslate("FlightExpedition", "Body scanned"),FSSDiscoveryScan:qsTranslate("FlightExpedition", "FSS scan"),FSSAllBodiesFound:qsTranslate("FlightExpedition", "FSS complete"),
        SAASignalsFound:qsTranslate("FlightExpedition", "DSS signals"),SAAScanComplete:qsTranslate("FlightExpedition", "Mapping"),FSSBodySignals:qsTranslate("FlightExpedition", "FSS signals"),
        LeaveBody:qsTranslate("FlightExpedition", "Leaving body"),Died:qsTranslate("FlightExpedition", "Death · check remaining data"),SellOrganicData:qsTranslate("FlightExpedition", "Biological data sold"),
        Log:qsTranslate("FlightExpedition", "First sample"),Sample:qsTranslate("FlightExpedition", "Sample collected"),Analyse:qsTranslate("FlightExpedition", "Analysis complete")})
    function load(next="stops",pos=0){
        tab=next;offset=pos;dirty=false
        const args={journal_tab:tab,offset:pos}
        if(entry)args.entry=entry
        if(chosen)args.stop_id=chosen
        panel.stations.journal("expedition",args)
    }
    function reset(){
        owner=flight.context||"";entry="";chosen="";dialog=""
        load()
    }
    Component.onCompleted:{ready=true;reset()}
    onUpdateKeyChanged:if(ready){
        if(busy)dirty=true
        else if(owner!==(flight.context||""))reset()
        else if(!archived)load(tab,offset)
    }
    onBusyChanged:if(ready && !busy && dirty)Qt.callLater(function(){
        if(owner!==(flight.context||""))reset()
        else load(tab,offset)
    })
    function write(){
        const args={}
        if(dialog==="start"){
            args.trip_name=titleInput.text.trim()
            if(goalInput.text)args.goal_cr=Number(goalInput.text)
        }else args.entry=trip.id
        const action=dialog==="start"?"begin_expedition":"end_expedition"
        dialog="";entry="";chosen="";tab="stops";offset=0
        panel.stations.journal(action,args)
    }
    function cr(v){return FlightTheme.number(v," CR")}
    function duration(s){
        if(typeof s!=="number")return "—"
        return s<60?s+qsTranslate("FlightExpedition", " s"):Math.floor(s/3600)+qsTranslate("FlightExpedition", " h ")+Math.floor(s/60)%60+qsTranslate("FlightExpedition", " min")
    }
    function stamp(t,shortTime=false){return t?new Date(t).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),shortTime?"hh:mm":"dd.MM · hh:mm"):"—"}
    function status(v){
        if(!v)return qsTranslate("FlightExpedition", "Scanned")
        if(v.state==="sampling")return v.progress?v.progress+qsTranslate("FlightExpedition", " of 3 samples"):qsTranslate("FlightExpedition", "Sample · start unknown")
        return ({aboard:qsTranslate("FlightExpedition", "Analysis · on board"),sold:qsTranslate("FlightExpedition", "Sold"),uncertain_sale:qsTranslate("FlightExpedition", "Sale unclear"),
                 uncertain_loss:qsTranslate("FlightExpedition", "Possible loss"),uncertain_gap:qsTranslate("FlightExpedition", "Journal gap")})[v.state]||"—"
    }
    function bodyName(v){
        const name=v.body || qsTranslate("FlightExpedition", "Body ")+v.body_id
        const prefix=(stop.system||"")+" "
        return name.startsWith(prefix)?name.slice(prefix.length):name
    }
    function eventLabel(e){return labels[e.stage||e.action]||qsTranslate("FlightExpedition", "Observation")}
    function eventDetail(e){
        if(e.action==="SellOrganicData")return cr(e.paid_cr)
        const where=e.body_id?bodyName(e):stop.system
        const what=e.name||(e.genera||[]).join(", ")||(typeof e.bio==="number"?qsTranslate("FlightExpedition", "Biological signals ")+e.bio:"")
        return [where,what].filter(Boolean).join(" · ")||qsTranslate("FlightExpedition", "Journal data")
    }
    function selectStop(id){chosen=id;load()}
    component Line:Txt {
        color:FlightTheme.paper;size:root.small?13:15;maximumLineCount:1;elide:Text.ElideRight
        wrapMode:Text.NoWrap;Layout.fillWidth:true;Layout.minimumWidth:0
    }
    component Caption:Line {color:FlightTheme.bright;size:root.small?12:14;font.letterSpacing:.6}
    component Rule:Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
    component Action:FlightButton {implicitHeight:root.small?29:34;typeSize:root.small?12:14;enabled:!root.busy}
    component Input:TextField {
        implicitHeight:36;color:FlightTheme.paper;placeholderTextColor:FlightTheme.muted
        font.family:Theme.family;font.pixelSize:15;selectByMouse:true;selectionColor:FlightTheme.edge
        background:Rectangle { color:FlightTheme.well;border.color:parent.activeFocus?FlightTheme.ink:FlightTheme.edge }
    }
    component Orb:Canvas {
        property int tone:0
        onToneChanged:requestPaint()
        onPaint:{
            const c=getContext("2d"),r=width/2
            c.reset()
            const g=c.createRadialGradient(r*.6,r*.5,0,r,r,r)
            g.addColorStop(0,["#bee7ff","#ffe4a3","#ffbea1","#fff3d4"][tone])
            g.addColorStop(.57,["#386881","#da8430","#cf5230","#c1af8a"][tone])
            g.addColorStop(1,"#070e1c")
            c.fillStyle=g;c.beginPath();c.arc(r,r,r,0,Math.PI*2);c.fill()
        }
    }
    RowLayout {
        anchors.fill:parent;spacing:root.small?7:10
        visible:!!root.page.summary && !root.error
        FlightFrame {
            Layout.fillWidth:true;Layout.fillHeight:true
            ColumnLayout {
                anchors.fill:parent;anchors.margins:root.pad;spacing:root.small?5:9
                RowLayout {
                    Layout.fillWidth:true
                    Caption {text:root.tabs[root.tab]||qsTranslate("FlightExpedition", "EXPEDITION LOG")}
                    Line {text:root.busy?qsTranslate("FlightExpedition", "Reading Journal…"):root.page.current?qsTranslate("FlightExpedition", "SHIP LOG"):qsTranslate("FlightExpedition", "RECALCULATING");color:root.page.current?FlightTheme.muted:FlightTheme.caution;size:12;horizontalAlignment:Text.AlignRight}
                }
                RowLayout {
                    visible:root.dialog==="" && root.tab==="stops"
                    Layout.fillWidth:true;spacing:6
                    ColumnLayout {
                        Layout.fillWidth:true;spacing:2
                        Caption {visible:!root.small;text:root.archived?qsTranslate("FlightExpedition", "COMPLETE"):root.trip.id?qsTranslate("FlightExpedition", "ACTIVE EXPEDITION"):qsTranslate("FlightExpedition", "PROFILE OVERVIEW")}
                        Line {objectName:"tripName";text:root.trip.name||qsTranslate("FlightExpedition", "Latest observations");strong:true;size:root.small?19:26}
                        Line {text:root.trip.id?root.duration(root.elapsed)+qsTranslate("FlightExpedition", " travelling · ")+root.duration(root.trip.play_s)+qsTranslate("FlightExpedition", " in game"):qsTranslate("FlightExpedition", "Start an expedition to track earnings");color:FlightTheme.muted}
                    }
                    Action {objectName:"tripHistory";text:root.archived?qsTranslate("FlightExpedition", "Current"):qsTranslate("FlightExpedition", "History");glyph:"clock";onClicked:root.archived?root.reset():root.load("archive")}
                    Action {objectName:"tripAction";visible:!root.archived;text:root.trip.id?qsTranslate("FlightExpedition", "Finish"):qsTranslate("FlightExpedition", "Start");onClicked:{
                        titleInput.clear();goalInput.clear()
                        root.dialog=root.trip.id?"end":"start"
                        if(root.dialog==="start")titleInput.forceActiveFocus()
                    }}
                }
                ColumnLayout {
                    visible:root.dialog!==""
                    Layout.fillWidth:true
                    Line {text:root.dialog==="start"?qsTranslate("FlightExpedition", "New expedition"):qsTranslate("FlightExpedition", "End “")+(root.trip.name||"")+qsTranslate("FlightExpedition", "”? Records will stay in History.");strong:true}
                    RowLayout {
                        visible:root.dialog==="start";Layout.fillWidth:true
                        Input {id:titleInput;objectName:"tripTitle";placeholderText:qsTranslate("FlightExpedition", "Name");maximumLength:60;Layout.fillWidth:true}
                        Input {id:goalInput;objectName:"tripGoal";placeholderText:qsTranslate("FlightExpedition", "Target in CR · optional");maximumLength:15;Layout.fillWidth:true;validator:RegularExpressionValidator{regularExpression:/[1-9][0-9]{0,14}/}}
                    }
                    RowLayout {
                        Action {objectName:"tripCancel";text:qsTranslate("FlightExpedition", "Cancel");onClicked:root.dialog=""}
                        Action {objectName:"tripConfirm";text:root.dialog==="start"?qsTranslate("FlightExpedition", "Start expedition"):qsTranslate("FlightExpedition", "Archive");selected:true
                            enabled:!root.busy && (root.dialog==="end" || (titleInput.text.trim().length>0 && (!goalInput.text||goalInput.acceptableInput)));onClicked:root.write()}
                    }
                }
                Rectangle {
                    visible:root.tab==="stops" && root.dialog===""
                    Layout.fillWidth:true;Layout.preferredHeight:root.small?102:145
                    color:"#07101d";clip:true
                    Canvas {
                        anchors.fill:parent
                        onPaint:{
                            const c=getContext("2d"),w=width,h=height;c.reset()
                            let g=c.createRadialGradient(w*.52,h*.65,0,w*.5,h*.65,w*.6)
                            g.addColorStop(0,"#18314f");g.addColorStop(1,"#040711")
                            c.fillStyle=g;c.fillRect(0,0,w,h);c.fillStyle="#c7e4ff"
                            for(let i=1;i<470;i++){
                                c.globalAlpha=.12+(i%9)*.055
                                c.fillRect(w*((i*.618034)%1),h*((i*i*.73127)%1),i%7?1:2,1)
                            }
                        }
                    }
                    Line {x:9;y:3;width:parent.width-18;size:12;text:qsTranslate("FlightExpedition", "Systems ")+(root.page.systems||0)+qsTranslate("FlightExpedition", "  ·  bodies scanned ")+(root.page.body_count||0);color:"#d5e8ff"}
                    Line {anchors.centerIn:parent;visible:!(root.page.stops||[]).length;text:qsTranslate("FlightExpedition", "Waiting for first Journal entry")}
                    Rectangle {visible:(root.page.stops||[]).length>1;anchors.centerIn:parent;width:parent.width*.8;height:2;color:"#6c91b4"}
                    Row {
                        anchors.fill:parent;anchors.leftMargin:30;anchors.rightMargin:30
                        Repeater {
                            model:root.page.stops||[]
                            delegate:Button {
                                id:node
                                required property var modelData
                                required property int index
                                readonly property bool active:root.stop.id===modelData.id
                                width:parent.width/Math.max(1,(root.page.stops||[]).length);height:parent.height
                                objectName:"tripStop"+index
                                Accessible.name:modelData.system||qsTranslate("FlightExpedition", "System unknown")
                                onClicked:root.selectStop(modelData.id)
                                ToolTip.visible:hovered;ToolTip.text:Accessible.name;ToolTip.delay:500
                                background:Rectangle {color:node.hovered||node.visualFocus?"#224286c1":"transparent"}
                                contentItem:Item {
                                    Line {anchors.bottom:halo.top;anchors.bottomMargin:2;width:parent.width;horizontalAlignment:Text.AlignHCenter;size:root.small?11:13;text:root.stamp(node.modelData.time);color:"#c8dff8"}
                                    Rectangle {
                                        id:halo;anchors.centerIn:parent;width:root.small?26:38;height:width;radius:width/2
                                        color:"#090f18";border.width:node.active?2:1;border.color:node.active?FlightTheme.bright:"#61809a"
                                        Orb {anchors.centerIn:parent;width:parent.width-6;height:width;tone:node.active?0:(node.index%3)+1}
                                    }
                                    Line {id:nameLabel;anchors.top:halo.bottom;anchors.topMargin:1;width:parent.width;horizontalAlignment:Text.AlignHCenter;text:node.Accessible.name;strong:true;size:root.small?13:17;fontSizeMode:Text.HorizontalFit;minimumPixelSize:11}
                                    Line {anchors.top:nameLabel.bottom;width:parent.width;horizontalAlignment:Text.AlignHCenter;text:node.modelData.completed?qsTranslate("FlightExpedition", "Collected ")+node.modelData.completed:node.active?qsTranslate("FlightExpedition", "Selected"):qsTranslate("FlightExpedition", "Stop");color:"#c8dff8";size:root.small?11:13}
                                }
                            }
                        }
                    }
                    Action {anchors.left:parent.left;anchors.verticalCenter:parent.verticalCenter;visible:!!root.page.previous;text:"‹";implicitWidth:28;hint:qsTranslate("FlightExpedition", "Earlier");onClicked:root.selectStop(root.page.previous)}
                    Action {anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;visible:!!root.page.following;text:"›";implicitWidth:28;hint:qsTranslate("FlightExpedition", "Later");onClicked:root.selectStop(root.page.following)}
                }
                Button {
                    id:resumeButton
                    objectName:"tripResume";Layout.fillWidth:true;implicitHeight:root.small?38:50
                    visible:root.tab==="stops" && !root.archived && !root.dialog
                    enabled:root.local && (root.research.bodies||[]).length>0
                    background:FlightFrame {arrow:true;selected:resumeButton.enabled;lit:resumeButton.hovered;focused:resumeButton.visualFocus}
                    contentItem:Column {
                        spacing:1
                        Caption {visible:!root.small;width:parent.width;text:qsTranslate("FlightExpedition", "CONTINUE EXPEDITION");size:12;horizontalAlignment:Text.AlignHCenter}
                        Line {width:parent.width;horizontalAlignment:Text.AlignHCenter;strong:true
                            text:root.resume?"❯ ❯   "+root.bodyName(root.sample)+" · "+(root.sample.progress?(root.sample.previous_session?qsTranslate("FlightExpedition", "check previous "):root.sample.progress===3?qsTranslate("FlightExpedition", "analysis pending · "):qsTranslate("FlightExpedition", "continue from "))+root.sample.progress+qsTranslate("FlightExpedition", " of 3 samples"):qsTranslate("FlightExpedition", "check sample")):
                                resumeButton.enabled?qsTranslate("FlightExpedition", "❯ ❯   Analyse current system"):root.local?qsTranslate("FlightExpedition", "Waiting for FSS biological signals"):qsTranslate("FlightExpedition", "Last system · ")+(root.summary.last_system||qsTranslate("FlightExpedition", "unknown"))}
                    }
                    onClicked:root.resumeRequested(root.resume?root.sample.body_id:"",root.resume?root.sample.species:"")
                }
                RowLayout {
                    visible:root.tab==="stops";enabled:!root.dialog;Layout.fillWidth:true;Layout.fillHeight:true;spacing:10
                    ColumnLayout {
                        Layout.preferredWidth:1;Layout.fillWidth:true;Layout.fillHeight:true;spacing:4
                        Line {objectName:"tripSystem";text:root.stop.system||qsTranslate("FlightExpedition", "No stop");size:root.small?17:22;strong:true}
                        Line {visible:!root.small;text:qsTranslate("FlightExpedition", "Landable bodies and organisms found");color:FlightTheme.muted}
                        ListView {
                            Layout.fillWidth:true;Layout.fillHeight:true;clip:true;model:root.page.bodies||[]
                            ScrollBar.vertical:MarvinScrollBar {}
                            Line {visible:!parent.count;text:qsTranslate("FlightExpedition", "No bodies yet");color:FlightTheme.muted}
                            delegate:RowLayout {
                                required property var modelData
                                width:ListView.view.width-9;height:root.small?42:52
                                Orb {Layout.preferredWidth:22;Layout.preferredHeight:22}
                                ColumnLayout {
                                    Layout.fillWidth:true;spacing:1
                                    Line {strong:true;text:parent.parent.modelData?root.bodyName(parent.parent.modelData):""}
                                    Line {color:FlightTheme.muted;text:(parent.parent.modelData.sample||{}).name||qsTranslate("FlightExpedition", "Species unidentified")}
                                }
                                Line {Layout.maximumWidth:parent.width*.46;text:root.status(parent.modelData.sample);color:FlightTheme.good;horizontalAlignment:Text.AlignRight;wrapMode:Text.Wrap;maximumLineCount:2}
                            }
                        }
                        RowLayout {
                            Action {objectName:"tripAtlas";text:root.small?qsTranslate("FlightExpedition", "Atlas"):qsTranslate("FlightExpedition", "Stop atlas");glyph:"planet";enabled:!!root.stop.address;onClicked:root.atlasRequested(root.stop.address)}
                            Action {text:qsTranslate("FlightExpedition", "All bodies");visible:(root.page.bodies||[]).length>0;onClicked:root.load("bodies")}
                        }
                    }
                    ColumnLayout {
                        Layout.preferredWidth:1;Layout.fillWidth:true;Layout.fillHeight:true;spacing:4
                        Caption {text:qsTranslate("FlightExpedition", "STOP TIMELINE")}
                        ListView {
                            id:timeline;Layout.fillWidth:true;Layout.fillHeight:true;clip:true;model:root.page.events||[]
                            ScrollBar.vertical:MarvinScrollBar {}
                            delegate:RowLayout {
                                id:tick
                                required property var modelData
                                width:ListView.view.width-9;height:root.small?43:53
                                Item {
                                    Layout.preferredWidth:12;Layout.fillHeight:true
                                    Rectangle {anchors.horizontalCenter:parent.horizontalCenter;width:1;height:parent.height;color:FlightTheme.edge}
                                    Rectangle {anchors.centerIn:parent;width:7;height:7;radius:4;color:FlightTheme.bright}
                                }
                                Line {Layout.fillWidth:false;text:root.stamp(tick.modelData.time,true);color:FlightTheme.bright}
                                ColumnLayout {
                                    Layout.fillWidth:true;spacing:1
                                    Line {strong:true;text:root.eventLabel(tick.modelData)}
                                    Line {color:FlightTheme.muted;text:root.eventDetail(tick.modelData)}
                                }
                            }
                            onCountChanged:if(count)Qt.callLater(function(){timeline.positionViewAtEnd()})
                            onHeightChanged:if(count)Qt.callLater(function(){timeline.positionViewAtEnd()})
                        }
                        Action {visible:(root.stop.events_count||0)>0;text:qsTranslate("FlightExpedition", "All events");onClicked:root.load("events")}
                    }
                }
                Loader { Layout.fillWidth:true;Layout.fillHeight:true;active:root.tab!=="stops";visible:active;sourceComponent:journalList }
            }
        }
        Loader {enabled:!root.dialog;Layout.preferredWidth:Math.max(258,root.width*.285);Layout.fillHeight:true;sourceComponent:ledger}
    }
    ColumnLayout {
        anchors.centerIn:parent;visible:root.error || !root.page.summary
        Line {text:root.error?qsTranslate("FlightExpedition", "Cannot access this Commander’s Journal"):qsTranslate("FlightExpedition", "Reading ship log…")}
        Action {visible:root.error;text:qsTranslate("FlightExpedition", "Refresh");onClicked:root.reset()}
    }
    Component {
        id:journalList
        ColumnLayout {
            Line {visible:!list.count;text:root.busy?qsTranslate("FlightExpedition", "Reading log…"):root.tab==="archive"?qsTranslate("FlightExpedition", "No completed expeditions"):qsTranslate("FlightExpedition", "No Journal entries");color:FlightTheme.muted}
            ListView {
                id:list;Layout.fillHeight:true;Layout.fillWidth:true;clip:true;spacing:5
                model:root.page.items||[];ScrollBar.vertical:MarvinScrollBar {}
                delegate:FlightFrame {
                    id:row
                    required property var modelData
                    required property int index
                    readonly property var v:modelData
                    width:ListView.view.width-10;height:content.implicitHeight+22
                    ColumnLayout {
                        id:content;anchors.verticalCenter:parent.verticalCenter;x:12;width:parent.width-24;spacing:3
                        Line {strong:true;text:{
                            const v=row.v
                            if(root.tab==="events")return root.stamp(v.time)+" · "+root.eventLabel(v)
                            if(root.tab==="bodies")return root.bodyName(v)+" · "+((v.sample||{}).name||qsTranslate("FlightExpedition", "Species unidentified"))
                            return (v.name||qsTranslate("FlightExpedition", "Unknown species"))+" · "+root.stamp(v.time||v.started)
                        }}
                        Txt {Layout.fillWidth:true;size:14;color:FlightTheme.muted;text:{
                            const v=row.v
                            if(root.tab==="events")return root.eventDetail(v)
                            if(root.tab==="bodies")return root.status(v.sample)
                            if(root.tab==="archive")return root.duration(v.duration_s)+" · "+root.cr(v.paid_cr)+qsTranslate("FlightExpedition", " during period")
                            if(root.tab==="samples")return (v.system||qsTranslate("FlightExpedition", "System unknown"))+qsTranslate("FlightExpedition", " · body ")+v.body_id+" · "+root.status(v)+qsTranslate("FlightExpedition", " · base ")+root.cr(v.base_cr)
                            return qsTranslate("FlightExpedition", "Payout ")+root.cr(v.paid_cr)+qsTranslate("FlightExpedition", " · base ")+root.cr(v.value_cr)+qsTranslate("FlightExpedition", " · bonus ")+root.cr(v.bonus_cr)+" · "+
                                (v.finding_id?qsTranslate("FlightExpedition", "unique Journal match"):qsTranslate("FlightExpedition", "collection location unknown"))
                        }}
                        Action {objectName:"tripOpen"+row.index;visible:root.tab==="archive";text:qsTranslate("FlightExpedition", "Open");onClicked:{root.entry=row.v.id;root.chosen="";root.load()}}
                    }
                }
            }
            RowLayout {
                Layout.fillWidth:true
                Action {objectName:"tripBack";text:qsTranslate("FlightExpedition", "Go to log");onClicked:root.load()}
                Item {Layout.fillWidth:true}
                Action {objectName:"tripPrev";visible:root.offset>0;text:qsTranslate("FlightExpedition", "Earlier");onClicked:root.load(root.tab,root.offset-8)}
                Line {Layout.fillWidth:false;text:(root.page.count?root.offset+1+"–"+Math.min(root.offset+8,root.page.count)+" / "+root.page.count:"")}
                Action {objectName:"tripNext";visible:root.page.count>root.offset+8;text:qsTranslate("FlightExpedition", "Next");onClicked:root.load(root.tab,root.offset+8)}
            }
        }
    }
    component Amount:Line {strong:true;size:root.small?20:26;font.family:FlightTheme.digits;fontSizeMode:Text.HorizontalFit;minimumPixelSize:14}
    component Balance:RowLayout {
        property string label
        property string amount
        Layout.fillWidth:true
        Line {text:parent.label;color:FlightTheme.muted}
        Line {text:parent.amount;strong:true;Layout.fillWidth:false}
    }
    Component {
        id:ledger
        FlightFrame {
            Flickable {
                anchors.fill:parent;anchors.margins:root.pad;clip:true;contentWidth:width;contentHeight:cash.implicitHeight
                boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
                ColumnLayout {
                    id:cash;width:parent.width-7;spacing:root.small?5:10
                    Caption {text:qsTranslate("FlightExpedition", "SHIP ACCOUNTS")}
                    Rectangle {
                        Layout.fillWidth:true;implicitHeight:aboard.implicitHeight+16
                        color:Qt.tint(FlightTheme.surface,Qt.rgba(.42,.59,.79,.10))
                        ColumnLayout {
                            id:aboard;width:parent.width-18;x:9;y:8;spacing:4
                            Caption {text:qsTranslate("FlightExpedition", "BIOLOGICAL DATA ON BOARD")}
                            Amount {objectName:"tripInventory";text:root.cr(root.summary.base_cr)}
                            Line {text:qsTranslate("FlightExpedition", "Base · estimated ")+(root.summary.priced||0)+qsTranslate("FlightExpedition", " of ")+(root.summary.aboard||0)}
                            Line {text:qsTranslate("FlightExpedition", "Bonus up to ")+root.cr(root.summary.possible_bonus_cr);color:FlightTheme.bright;visible:root.summary.base_cr>0}
                            Line {visible:root.summary.base_cr>0;text:qsTranslate("FlightExpedition", "Total up to ")+root.cr(root.summary.maximum_cr);color:FlightTheme.bright}
                            Txt {text:qsTranslate("FlightExpedition", "Depends on first sale");visible:root.summary.base_cr>0;color:FlightTheme.muted;size:13;Layout.fillWidth:true}
                            Txt {visible:!root.summary.baseline_known;text:qsTranslate("FlightExpedition", "Initial balance unknown");color:FlightTheme.caution;size:13;Layout.fillWidth:true}
                            Txt {visible:root.summary.uncertain>0;text:qsTranslate("FlightExpedition", "Review required · ")+root.summary.uncertain;color:FlightTheme.caution;size:13;Layout.fillWidth:true}
                            Action {objectName:"tripSamples";text:qsTranslate("FlightExpedition", "All sets");onClicked:root.load("samples")}
                        }
                    }
                    Caption {text:root.trip.id?qsTranslate("FlightExpedition", "SALES IN PERIOD"):qsTranslate("FlightExpedition", "SALES HISTORY")}
                    Amount {objectName:"tripPayment";visible:!!root.trip.id;text:root.cr(root.trip.paid_cr)}
                    Balance {visible:!!root.trip.id;label:qsTranslate("FlightExpedition", "Base payout");amount:root.cr(root.trip.value_cr)}
                    Rule {visible:!!root.trip.id}
                    Balance {visible:!!root.trip.id;label:qsTranslate("FlightExpedition", "Bonus");amount:root.cr(root.trip.bonus_cr)}
                    Rule {visible:!!root.trip.id}
                    Balance {visible:!!root.trip.id;label:qsTranslate("FlightExpedition", "In-game earnings");amount:FlightTheme.number(root.trip.cr_per_hour,qsTranslate("FlightExpedition", " CR/h"))}
                    Txt {visible:!!root.trip.reason;color:FlightTheme.muted;size:13;Layout.fillWidth:true
                        text:({unknown_play_time:qsTranslate("FlightExpedition", "Play time updated after session ends"),incomplete_sale:qsTranslate("FlightExpedition", "Some amounts unknown"),
                            unattributed_sales:qsTranslate("FlightExpedition", "Some payouts may belong to other expeditions")})[root.trip.reason]||""}
                    Action {objectName:"tripSales";text:qsTranslate("FlightExpedition", "Show sales");onClicked:root.load("sales")}
                    Rule {visible:!!root.trip.goal_cr}
                    Caption {visible:!!root.trip.goal_cr;text:qsTranslate("FlightExpedition", "TARGET · ")+root.cr(root.trip.goal_cr)}
                    Rectangle {
                        visible:!!root.trip.goal_cr && typeof root.trip.attributed_cr==="number"
                        Layout.fillWidth:true;implicitHeight:5;color:FlightTheme.edge
                        Rectangle {height:parent.height;width:parent.width*Math.min(1,(root.trip.attributed_cr||0)/(root.trip.goal_cr||1));color:FlightTheme.good}
                    }
                    Line {visible:!!root.trip.goal_cr;text:qsTranslate("FlightExpedition", "Credited ")+root.cr(root.trip.attributed_cr)}
                    Line {text:"Journal · EDGPT · EDEXO";size:12;color:FlightTheme.muted}
                }
            }
        }
    }
}
