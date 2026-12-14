import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

RowLayout {
    id:root
    required property var host
    readonly property bool small:host.small
    readonly property var state:panel.stations.atlasState
    readonly property var page:state.page||({})
    readonly property var system:page.system||({})
    readonly property var bodies:page.items||[]
    readonly property var limits:page.limitations||[]
    readonly property var labels:({star:qsTranslate("FlightAtlas", "Star"),planet:qsTranslate("FlightAtlas", "Planet"),moon:qsTranslate("FlightAtlas", "Moon"),unknown:qsTranslate("FlightAtlas", "Body")})
    readonly property var nodes:tree(bodies)
    readonly property var matches:nodes.filter(n=>(!kind||n.body.kind===kind) &&
        (!term.text.trim()||n.body.name.toLowerCase().includes(term.text.trim().toLowerCase())||"#"+n.body.body_id===term.text.trim()))
    readonly property var selected:matches.find(n=>n.body.body_id===choice)?.body||matches[0]?.body||null
    readonly property var parentNode:nodes.find(n=>n.body.body_id===selected?.parent_id)
    property string kind:""
    property string choice:""
    property bool listing:false
    property bool info:false
    property bool expanded:false
    spacing:9
    Component.onCompleted:{
        const q=host.atlasQuery
        input.text=q.name || (q.system_address?"#"+q.system_address:"")
        kind=q.body_type||""
        term.text=q.body_name||(q.body_id?"#"+q.body_id:"")
    }
    function tree(items){
        const all={},result=[]
        for(const b of items)all[b.body_id]={body:b,parent:null,children:[],depth:0}
        for(const b of items){
            const n=all[b.body_id],p=all[b.parent_id]
            if(p){n.parent=p;p.children.push(n)}
        }
        function walk(n,depth){
            n.depth=depth;result.push(n)
            for(const child of n.children)walk(child,depth+1)
        }
        for(const b of items)if(!all[b.body_id].parent)walk(all[b.body_id],0)
        return result
    }
    function shortName(b){
        return system.name && b.name.startsWith(system.name+" ")?b.name.slice(system.name.length+1):b.name
    }
    function choose(b,center){
        if(!matches.some(n=>n.body.body_id===b.body_id)){kind="";term.clear()}
        choice=b.body_id;info=false;listing=false
        if(center)scene.focusBody(b)
    }
    function step(dir){
        const i=matches.findIndex(n=>n.body.body_id===selected?.body_id)
        if(matches[i+dir])choose(matches[i+dir].body,true)
    }
    function lookup(query){
        term.clear();kind="";choice="";listing=false;info=false
        host.showAtlas(query)
    }
    function refine(){
        const q=Object.assign({},host.atlasQuery)
        delete q.body_type;delete q.body_id;delete q.body_name
        if(kind)q.body_type=kind
        const t=term.text.trim()
        if(/^#(0|[1-9][0-9]{0,9})$/.test(t))q.body_id=t.slice(1)
        else if(t)q.body_name=t
        panel.stations.refine(q)
    }
    function openName(){
        const name=input.text.trim()
        if(!name)return
        if(/^#[1-9][0-9]{0,19}$/.test(name))lookup({system_address:name.slice(1)})
        else lookup({name:name})
    }
    function status(){
        if(state.phase==="loading")return qsTranslate("FlightAtlas", "Opening system…")
        if(state.phase==="expired")return qsTranslate("FlightAtlas", "Snapshot expired. Reopen system.")
        if(state.phase==="unavailable")return qsTranslate("FlightAtlas", "EDGPT query error")
        if(state.phase==="cancelled")return qsTranslate("FlightAtlas", "Request cancelled")
        if(limits.includes("missing_origin"))return qsTranslate("FlightAtlas", "Specify a system or wait for game data")
        if(page.candidates?.length)return qsTranslate("FlightAtlas", "Choose system by name and ID")
        if(!page.system)return host.online?qsTranslate("FlightAtlas", "No results"):qsTranslate("FlightAtlas", "No system in Journal. Check source.")
        if(!bodies.length)return qsTranslate("FlightAtlas", "No body data")
        if(!matches.length)return qsTranslate("FlightAtlas", "No matches")
        return ""
    }
    function percent(data){
        return Object.keys(data||{}).map(k=>k+"  "+FlightTheme.number(data[k],"%")).join("\n")
    }
    onSelectedChanged:{dossier.contentY=0;expanded=false}
    onStateChanged:if(state.phase==="idle" && visible)Qt.callLater(function(){
        if(root.visible && state.phase==="idle"){
            input.clear();term.clear();kind="";choice="";listing=false;info=false
            host.atlasQuery={}
            panel.stations.lookup({},false)
        }
    })
    component Line:Txt {
        maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap;size:root.small?13:15;color:FlightTheme.paper
    }
    component Action:FlightButton {
        implicitHeight:root.small?29:34;typeSize:root.small?13:14
        leftPadding:6;rightPadding:6;implicitWidth:contentItem.implicitWidth+15
    }
    component Field:TextField {
        implicitHeight:root.small?30:34;color:FlightTheme.paper;placeholderTextColor:FlightTheme.muted
        font.family:Theme.family;font.pixelSize:14;maximumLength:96;selectByMouse:true
        background:Rectangle {color:FlightTheme.well;border.color:parent.activeFocus?FlightTheme.ink:FlightTheme.edge}
    }
    FlightFrame {
        Layout.fillWidth:true;Layout.fillHeight:true
        ColumnLayout {
            anchors.fill:parent;anchors.margins:root.small?10:14;spacing:root.small?4:8
            RowLayout {
                Line {text:qsTranslate("FlightAtlas", "SYSTEM ATLAS");font.letterSpacing:1;color:FlightTheme.bright;Layout.fillWidth:true}
                Line {text:qsTranslate("FlightAtlas", "Body relationships · not to scale");size:12;color:FlightTheme.muted}
            }
            GridLayout {
                columns:root.small?1:2;rowSpacing:3;Layout.fillWidth:true
                Line {objectName:"atlasSystem";Layout.fillWidth:true;text:root.system.name||qsTranslate("FlightAtlas", "Find system");size:root.small?21:27;strong:true}
                RowLayout {
                    Layout.fillWidth:root.small;spacing:5
                    Field {id:input;objectName:"atlasInput";Layout.fillWidth:root.small;Layout.preferredWidth:190;placeholderText:qsTranslate("FlightAtlas", "Name or #ID");onAccepted:root.openName()}
                    Action {objectName:"atlasOpen";text:qsTranslate("FlightAtlas", "Open");enabled:!!input.text.trim();onClicked:root.openName()}
                    Action {objectName:"atlasHere";text:qsTranslate("FlightAtlas", "Current");onClicked:{input.clear();root.lookup({})}}
                    Action {visible:root.host.atlasBusy;text:qsTranslate("FlightAtlas", "Cancel");onClicked:panel.stations.cancel()}
                }
            }
            Item {
                Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                AtlasMap {id:scene;objectName:"atlasMap";chart:root;anchors.fill:parent;visible:!root.listing && !!root.matches.length}
                ListView {
                    anchors.fill:parent;clip:true;visible:root.listing && !!root.matches.length
                    model:visible?root.matches:[]
                    ScrollBar.vertical:ScrollBar {}
                    delegate:Action {
                        required property var modelData
                        objectName:"atlasBody"+modelData.body.body_id
                        width:ListView.view.width-12
                        selected:root.selected?.body_id===modelData.body.body_id
                        contentItem:Line {
                            text:"  ".repeat(modelData.depth)+(modelData.depth?"↳  ":"")+modelData.body.name+"  ·  "+
                                root.labels[modelData.body.kind]+"  ·  #"+modelData.body.body_id
                        }
                        onClicked:root.choose(modelData.body,true)
                    }
                }
                ColumnLayout {
                    anchors.fill:parent;visible:!root.matches.length
                    Txt {Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter;text:root.status();color:FlightTheme.bright;strong:true}
                    ListView {
                        visible:count>0;model:root.page.candidates||[];Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                        ScrollBar.vertical:ScrollBar {}
                        delegate:Action {
                            required property var modelData
                            width:ListView.view.width-12
                            contentItem:Line {text:modelData.name+"  ·  #"+modelData.system_address+"  ·  "+modelData.source}
                            onClicked:{input.text=modelData.name;root.lookup({name:modelData.name,system_address:modelData.system_address})}
                        }
                    }
                }
            }
            RowLayout {
                spacing:4
                Field {id:term;objectName:"atlasFind";placeholderText:qsTranslate("FlightAtlas", "Body or #ID");Layout.fillWidth:true
                    onTextEdited:if(text)root.listing=true
                    onAccepted:{root.refine();if(root.selected)root.choose(root.selected,true)}}
                Repeater {
                    model:["star","planet","moon"]
                    Action {
                        required property string modelData
                        objectName:"atlasFilter_"+modelData;selected:root.kind===modelData
                        text:root.labels[modelData]+" · "+root.bodies.filter(b=>b.kind===modelData).length
                        onClicked:{root.kind=selected?"":modelData;root.listing=!!root.kind;root.refine()}
                    }
                }
                Action {text:root.listing?qsTranslate("FlightAtlas", "Map"):qsTranslate("FlightAtlas", "Body tree");objectName:"atlasTree";onClicked:root.listing=!root.listing}
            }
            RowLayout {
                Line {
                    Layout.fillWidth:true;color:root.limits.includes("expired_cache")||root.host.errors[root.page.provider]?FlightTheme.caution:FlightTheme.muted
                    text:(root.page.source||"EDGPT")+(root.page.cached?qsTranslate("FlightAtlas", " · cache"):"")+
                        (root.limits.includes("expired_cache")?qsTranslate("FlightAtlas", " · stale"):"")+" · "+
                        (root.host.errors[root.page.provider]||(
                        (root.page.origin_mode==="last_known"&&!root.host.atlasQuery.name&&!root.host.atlasQuery.system_address?qsTranslate("FlightAtlas", "Latest · "):"")+
                        (root.page.known_bodies||0)+" / "+(root.system.expected_bodies??"?")+qsTranslate("FlightAtlas", " bodies")+
                        (root.limits.includes("partial_body_coverage")?qsTranslate("FlightAtlas", " · partial"):"")))
                }
                Action {objectName:"atlasInfo";text:qsTranslate("FlightAtlas", "System and ports");selected:root.info;onClicked:{root.info=!root.info;dossier.contentY=0}}
            }
        }
    }
    FlightFrame {
        Layout.fillHeight:true;Layout.preferredWidth:root.small?root.width*.32:Math.min(462,root.width*.29)
        Flickable {
            id:dossier;anchors.fill:parent;anchors.margins:root.small?10:15;clip:true
            contentWidth:width;contentHeight:details.implicitHeight;boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:ScrollBar {}
            ColumnLayout {
                id:details;width:parent.width-6;spacing:root.small?6:12
                readonly property var body:root.selected||({})
                readonly property bool show:!!root.selected && !root.info
                Line {text:details.show?qsTranslate("FlightAtlas", "BODY DETAILS"):qsTranslate("FlightAtlas", "SYSTEM DETAILS");font.letterSpacing:1;color:FlightTheme.bright}
                Item {
                    visible:details.show;Layout.fillWidth:true;Layout.preferredHeight:root.small?100:Math.min(190,root.height*.27)
                    AtlasMap {anchors.fill:parent;chart:root;portrait:true}
                    ColumnLayout {
                        x:parent.height;anchors.verticalCenter:parent.verticalCenter;width:parent.width-x-4;spacing:2
                        Line {text:(root.labels[details.body.kind]||"").toUpperCase();size:13;color:"#c1cfe2";font.letterSpacing:1}
                        Line {objectName:"atlasTitle";Layout.fillWidth:true;text:root.selected?root.shortName(root.selected):"";size:root.small?22:29;strong:true;color:"#f1f6ff"}
                        Txt {Layout.fillWidth:true;text:details.body.subtype||qsTranslate("FlightAtlas", "Unknown type");size:root.small?12:14;color:"#c1cfe2";maximumLineCount:3;elide:Text.ElideRight}
                    }
                }
                RowLayout {
                    visible:details.show;Layout.fillWidth:true;spacing:5
                    Repeater {
                        model:[[details.body.temperature_k," K",qsTranslate("FlightAtlas", "Temperature")],[details.body.gravity_g," g",qsTranslate("FlightAtlas", "Gravity")],[details.body.arrival_ls,"",qsTranslate("FlightAtlas", "ls from star")]]
                        ColumnLayout {
                            required property var modelData
                            spacing:1;Layout.fillWidth:true;Layout.minimumWidth:0
                            Line {Layout.fillWidth:true;strong:true;size:root.small?15:20;text:parent.modelData[1]===" g" && typeof parent.modelData[0]==="number"?Number(parent.modelData[0].toFixed(3)).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",3)+" g":FlightTheme.number(parent.modelData[0],parent.modelData[1])}
                            Line {text:parent.modelData[2];size:root.small?11:13;color:FlightTheme.muted}
                        }
                    }
                }
                Repeater {
                    model:details.show?[
                        [qsTranslate("FlightAtlas", "Landing"),details.body.landable===true?qsTranslate("FlightAtlas", "Available per snapshot"):details.body.landable===false?qsTranslate("FlightAtlas", "No"):qsTranslate("FlightAtlas", "Unknown")],
                        [qsTranslate("FlightAtlas", "Atmosphere"),details.body.atmosphere],[qsTranslate("FlightAtlas", "Body"),details.body.name+" · #"+details.body.body_id],
                        [qsTranslate("FlightAtlas", "Parent"),root.parentNode?.body.name||qsTranslate("FlightAtlas", "No data")]
                    ]:root.page.system?[
                        [qsTranslate("FlightAtlas", "System"),root.system.name],["ID",root.system.system_address],[qsTranslate("FlightAtlas", "Region"),root.system.region],
                        [qsTranslate("FlightAtlas", "XYZ · ly"),root.system.coordinates_ly?.join(" / ")],[qsTranslate("FlightAtlas", "Population"),FlightTheme.number(root.system.population,"")],
                        [qsTranslate("FlightAtlas", "Permit"),root.system.needs_permit===true?qsTranslate("FlightAtlas", "Required"):root.system.needs_permit===false?qsTranslate("FlightAtlas", "Not required"):qsTranslate("FlightAtlas", "Unknown")]
                    ]:[]
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth:true;spacing:4
                        RowLayout {
                            Line {text:parent.parent.modelData[0];color:FlightTheme.muted}
                            Txt {Layout.fillWidth:true;horizontalAlignment:Text.AlignRight;text:parent.parent.modelData[1]||"—";color:FlightTheme.paper;size:root.small?13:15}
                        }
                        Rectangle {Layout.fillWidth:true;height:1;opacity:.45;color:FlightTheme.edge}
                    }
                }
                Action {
                    objectName:"atlasResearch"
                    visible:details.show && root.system.system_address===root.host.flight.science?.system_address &&
                            !!root.host.flight.science?.bodies?.some(b=>b.body_id===details.body.body_id)
                    text:qsTranslate("FlightAtlas", "Biological signals · FSS / DSS")
                    onClicked:root.host.scienceRequested(details.body.body_id)
                }
                Txt {
                    objectName:"atlasObservation";Layout.fillWidth:true;size:13;color:FlightTheme.muted
                    readonly property var fact:details.show?details.body:root.system
                    text:fact.source?fact.source+" · "+host.stamp(fact.source_time)+(root.page.fetched_at?qsTranslate("FlightAtlas", "\nQuery · ")+host.stamp(root.page.fetched_at):""):qsTranslate("FlightAtlas", "Select system")
                }
                Action {visible:details.show && !!root.parentNode;text:qsTranslate("FlightAtlas", "Go to parent");objectName:"atlasParent";onClicked:root.choose(root.parentNode.body,true)}
                Action {visible:details.show;objectName:"atlasMaterials";text:(root.expanded?"▾":"▸")+qsTranslate("FlightAtlas", "  Composition and materials");onClicked:root.expanded=!root.expanded}
                Txt {visible:root.expanded && details.show;Layout.fillWidth:true;color:FlightTheme.paper
                    text:qsTranslate("FlightAtlas", "Atmosphere\n")+(root.percent(details.body.composition_pct)||qsTranslate("FlightAtlas", "No data"))+qsTranslate("FlightAtlas", "\nMaterials\n")+(root.percent(details.body.materials_pct)||qsTranslate("FlightAtlas", "No data"))}
                Txt {
                    visible:!details.show && !!root.page.system;Layout.fillWidth:true;size:14;color:FlightTheme.bright
                    text:qsTranslate("FlightAtlas", "Fixed ports · ")+(root.page.ports||[]).length+qsTranslate("FlightAtlas", "\nPartial results. Check access in game.")
                }
                Repeater {
                    model:details.show?[]:root.page.ports||[]
                    Txt {
                        required property var modelData
                        Layout.fillWidth:true;size:14;color:FlightTheme.paper
                        text:modelData.name+" · "+FlightTheme.number(modelData.arrival_ls,qsTranslate("FlightAtlas", " ls"))+"\n"+modelData.source+" · "+host.stamp(modelData.source_time)
                    }
                }
            }
        }
    }
}
