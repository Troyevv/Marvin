import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id:root
    required property var flight
    required property var ui
    signal atlasRequested(var query)
    readonly property var dataSet:flight.science || ({})
    readonly property var rows:dataSet.bodies || []
    readonly property bool compact:width<1160 || height<485
    readonly property string address:dataSet.system_address || ""
    readonly property string target:ui.science_body || ""
    property string selected:""
    property int species:0
    property bool surface:false
    property bool expedition:false
    readonly property string sampleRevision:String(dataSet.surface_revision||"")
    onSampleRevisionChanged:{
        if(sampleRevision){surface=true;selected=dataSet.surface_body;species=0}
    }
    function fieldItems(){
        const items=(body.cycles||[]).slice().sort((a,b)=>Number(b.current)-Number(a.current))
        for(const c of estimate.candidates||[]){
            if(!c.observed)items.push(c)
        }
        for(const g of body.genera||[]){
            if(!items.some(c=>c.genus===g.token))items.push({genus:g.token,name:g.localized||g.name||qsTranslate("FlightScience", "Unknown genus"),genusOnly:true})
        }
        return items
    }
    function status(b){
        const cycles=b.cycles||[]
        const done=cycles.filter(c=>c.state==="complete").length
        const skipped=(b.skipped_genera||[]).length
        if(b.skipped)return qsTranslate("FlightScience", "Body skipped")
        if(done || skipped)return qsTranslate("FlightScience", "Collected ")+done+(skipped?qsTranslate("FlightScience", " · skipped ")+skipped:"")
        return cycles.some(c=>c.current)?qsTranslate("FlightScience", "Sampling"):b.body_id===target?qsTranslate("FlightScience", "Selected for HUD"):b.previous_visit?qsTranslate("FlightScience", "Previous visit"):b.dss?qsTranslate("FlightScience", "DSS data"):b.landable===false?qsTranslate("FlightScience", "Not landable"):qsTranslate("FlightScience", "FSS scan")
    }
    property bool details:false
    readonly property var body:rows.find(v=>v.body_id===(selected||(surface && dataSet.surface_body)||target)) || rows[0] || ({})
    readonly property var estimate:body.estimate || ({})
    readonly property var candidates:surface?fieldItems():(estimate.candidates || [])
    readonly property var candidate:candidates[species] || candidates[0] || ({})
    // A Status refresh with the same taxon must preserve the frame and zoom.
    readonly property string photoGenus:surface ? candidate.genus||"" : ""
    readonly property string speciesId:surface ? candidate.id||"" : ""
    readonly property string variant:surface ? candidate.variant||"" : ""
    readonly property var photos:speciesId ? panel.stations.organismPhotos(photoGenus,speciesId,variant) : []
    property int frameIndex:0
    property bool enlarged:false
    readonly property var frame:photos[frameIndex] || photos[0] || ({})
    onPhotosChanged:{frameIndex=0;enlarged=false}
    readonly property var genera:body.genera || []
    readonly property bool has:!!body.body_id
    readonly property string empty:({empty:qsTranslate("FlightScience", "FSS complete · no biological signals"),partial:qsTranslate("FlightScience", "Scan incomplete"),
        inconsistent:qsTranslate("FlightScience", "FSS counts differ"),complete:qsTranslate("FlightScience", "Scan complete")})[dataSet.state] || qsTranslate("FlightScience", "No FSS data")
    readonly property string counter:"FSS  "+num(dataSet.scanned)+" / "+num(dataSet.total)
    onAddressChanged:{selected="";species=0;details=false;surface=!!sampleRevision}
    onBodyChanged:if(species>=candidates.length)species=0
    function num(v,s=""){return FlightTheme.number(v,s)}
    function flag(v){return v===true?qsTranslate("FlightScience", "Yes"):v===false?qsTranslate("FlightScience", "No"):"—"}
    function shortName(b){
        const prefix=(dataSet.system||"")+" "
        return b.name?(b.name.startsWith(prefix)?b.name.slice(prefix.length):b.name):b.body_id?qsTranslate("FlightScience", "Body ")+b.body_id:"—"
    }
    function range(){
        if(!estimate.covered)return qsTranslate("FlightScience", "Not assessed")
        function m(v){return (v/1000000).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",2)}
        return m(estimate.min_cr)+(estimate.min_cr!==estimate.max_cr?"–"+m(estimate.max_cr):"")+qsTranslate("FlightScience", " M CR")
    }
    function environment(){
        const a=body.atmosphere
        if(!a)return "—"
        const gas={"methane":qsTranslate("FlightScience", "methane"),"carbon dioxide":qsTranslate("FlightScience", "carbon dioxide"),"argon":qsTranslate("FlightScience", "argon"),"ammonia":qsTranslate("FlightScience", "ammonia"),"nitrogen":qsTranslate("FlightScience", "nitrogen"),"neon":qsTranslate("FlightScience", "neon"),"oxygen":qsTranslate("FlightScience", "oxygen")}
        return a.startsWith("thin ")?qsTranslate("FlightScience", "Thin · ")+(gas[a.slice(5).replace(" atmosphere","")]||a.slice(5)):a
    }
    function genusText(){return genera.map(g=>g.localized||g.name||g.token).join(" · ")}
    spacing:compact?6:10
    component Line: Txt {
        size:14;color:FlightTheme.paper;maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap
    }
    component Caption: Line { color:FlightTheme.bright;size:13;font.letterSpacing:.8 }
    component Rule: Rectangle { Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge }
    component Note: Txt { size:14;color:FlightTheme.muted;Layout.fillWidth:true }
    RowLayout {
        Layout.fillWidth:true;spacing:7
        FlightButton { text:qsTranslate("FlightScience", "Flight");onClicked:panel.selectFlightSection("navigation") }
        FlightButton { text:"FSS / DSS";selected:!root.surface && !root.expedition;onClicked:{root.expedition=false;root.details=false;root.surface=false;root.species=0} }
        FlightButton { objectName:"surfaceTab";text:qsTranslate("FlightScience", "Surface");selected:root.surface && !root.expedition;enabled:root.has;onClicked:{root.expedition=false;root.surface=true;root.species=0} }
        FlightButton { objectName:"expeditionTab";text:qsTranslate("FlightScience", "Expedition");selected:root.expedition;onClicked:root.expedition=true }
        FlightButton { text:qsTranslate("FlightScience", "Timeline");onClicked:panel.openFlightSectionDetail("research") }
        Item { Layout.fillWidth:true }
        Glyph {symbol:"planet";color:FlightTheme.bright;Layout.preferredWidth:18;Layout.preferredHeight:18}
        Line { text:root.dataSet.system||qsTranslate("FlightScience", "System unknown");color:FlightTheme.muted;Layout.minimumWidth:0;Layout.maximumWidth:root.width*.32;Layout.fillWidth:true;horizontalAlignment:Text.AlignRight }
    }
    Loader {
        Layout.fillWidth:true;Layout.fillHeight:true;active:root.expedition;visible:active
        sourceComponent:FlightExpedition {
            flight:root.flight
            onAtlasRequested:address=>root.atlasRequested({system_address:address})
            onResumeRequested:(bodyId,token)=>{
                root.selected=bodyId
                root.surface=!!token
                root.species=Math.max(0,root.fieldItems().findIndex(c=>c.species===token))
                root.expedition=false
            }
        }
    }
    RowLayout {
        visible:!root.expedition
        Layout.fillHeight:true;Layout.fillWidth:true;spacing:root.compact?6:10
        FlightFrame {
            Layout.fillHeight:true;Layout.preferredWidth:Math.max(202,root.width*.21)
            ColumnLayout {
                anchors.fill:parent;anchors.margins:root.compact?9:14;spacing:9
                RowLayout {
                    Layout.fillWidth:true
                    Caption { text:qsTranslate("FlightScience", "EXPLORATION TARGETS");size:root.compact?12:14 }
                    Line {visible:!root.compact; text:root.dataSet.system||"";horizontalAlignment:Text.AlignRight;size:12;color:FlightTheme.muted;Layout.fillWidth:true;Layout.minimumWidth:0 }
                }
                Note { visible:!root.has;text:root.empty }
                ListView {
                    id:targets
                    Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:7
                    model:root.rows;boundsBehavior:Flickable.StopAtBounds
                    ScrollBar.vertical:MarvinScrollBar {}
                    delegate:Button {
                        id:tile
                        required property var modelData
                        required property int index
                        readonly property var b:modelData
                        readonly property bool active:b.body_id===root.body.body_id
                        objectName:"scienceTarget"+index
                        width:targets.width;padding:9
                        height:Math.max(root.compact?71:77,implicitContentHeight+topPadding+bottomPadding)
                        Accessible.name:b.name||root.shortName(b)
                        onClicked:{root.selected=b.body_id;root.species=0;root.details=false}
                        background:FlightFrame {cut:9;selected:tile.active;focused:tile.visualFocus;lit:tile.hovered}
                        contentItem:RowLayout {
                            spacing:7
                            Canvas {
                                visible:tile.width>243
                                Layout.preferredWidth:40;Layout.preferredHeight:40
                                onPaint:{
                                    const c=getContext("2d");c.reset()
                                    let g=c.createRadialGradient(13,12,1,20,20,19)
                                    g.addColorStop(0,"#ade6fc");g.addColorStop(.55,"#397997");g.addColorStop(1,"#071520")
                                    c.fillStyle=g;c.beginPath();c.arc(20,20,19,0,Math.PI*2);c.fill()
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:2
                                Line { text:root.shortName(tile.b);strong:true;size:18;Layout.fillWidth:true }
                                Line { text:root.status(tile.b);color:FlightTheme.muted;size:13;Layout.fillWidth:true }
                                Line { objectName:"targetDistance"+tile.index;text:root.num(tile.b.arrival_ls,qsTranslate("FlightScience", " ls"));size:12;color:FlightTheme.muted;Layout.fillWidth:true }
                            }
                            ColumnLayout {
                                spacing:6
                                Line { text:root.num(tile.b.signals)+qsTranslate("FlightScience", " bio");color:tile.active?FlightTheme.good:FlightTheme.bright;size:13 }
                                Row {
                                    spacing:3
                                    Repeater {
                                        model:Math.min(tile.b.signals||0,5)
                                        Rectangle {width:7;height:4;color:tile.b.dss?FlightTheme.good:FlightTheme.ink}
                                    }
                                }
                            }
                        }
                    }
                }
                Note {visible:!!root.dataSet.truncated;text:qsTranslate("FlightScience", "Showing ")+root.rows.length+qsTranslate("FlightScience", " of ")+root.dataSet.bio_bodies+qsTranslate("FlightScience", " · full snapshot via MCP")}
                Rule {}
                Line { text:root.counter+"   ·   "+(root.dataSet.state==="partial"?(typeof root.dataSet.progress==="number"?root.num(root.dataSet.progress*100," %"):qsTranslate("FlightScience", "in progress")):root.dataSet.state==="unobserved"?qsTranslate("FlightScience", "no data"):root.num(root.dataSet.signals)+qsTranslate("FlightScience", " bio"));strong:true;Layout.fillWidth:true }
            }
        }
        FlightFrame {
            Layout.fillHeight:true;Layout.fillWidth:true;Layout.minimumWidth:260
            ColumnLayout {
                anchors.fill:parent;anchors.margins:root.compact?9:14;spacing:8
                RowLayout {
                    Layout.fillWidth:true
                    Caption { text:qsTranslate("FlightScience", "SCIENCE SCANNER");Layout.fillWidth:true }
                    FlightButton {
                        objectName:"photoNext";visible:root.photos.length>1
                        text:qsTranslate("FlightScience", "Image ")+(root.frameIndex+1)+" / "+root.photos.length+"  ›"
                        hint:qsTranslate("FlightScience", "Next image of this species");typeSize:12;implicitHeight:28
                        onClicked:{root.enlarged=false;root.frameIndex=(root.frameIndex+1)%root.photos.length}
                    }
                    FlightButton {
                        objectName:"photoZoom";visible:!!root.frame.file;enabled:photo.ready
                        text:root.enlarged?qsTranslate("FlightScience", "Full image"):qsTranslate("FlightScience", "Zoom in")
                        hint:qsTranslate("FlightScience", "Drag to pan the enlarged image");typeSize:12;implicitHeight:28
                        selected:root.enlarged;onClicked:root.enlarged=!root.enlarged
                    }
                    Line { visible:!root.photos.length;text:root.surface?qsTranslate("FlightScience", "FIELD ANALYSIS"):root.body.dss?"DSS":"FSS";color:FlightTheme.muted;size:12 }
                }
                Item {
                    id:scene
                    Layout.fillHeight:true;Layout.fillWidth:true;clip:true
                    Canvas {
                        anchors.fill:parent
                        property color accent:FlightTheme.ink
                        onAccentChanged:requestPaint()
                        onPaint:{
                            const c=getContext("2d"),w=width,h=height,x=w/2,y=h*.51,r=Math.min(w*.33,h*.286)
                            c.reset()
                            let g=c.createRadialGradient(x,y,0,x,y,w*.64)
                            g.addColorStop(0,"#17365a");g.addColorStop(1,"#050a11")
                            c.fillStyle=g;c.fillRect(0,0,w,h)
                            c.fillStyle="#bddcff"
                            for(let i=1;i<560;i++){
                                c.globalAlpha=.12+(i%9)*.049
                                c.fillRect(w*((i*0.618034)%1),h*((i*i*0.73127)%1),i%4?1:2,1)
                            }
                            c.strokeStyle=accent.toString();c.globalAlpha=.14;c.lineWidth=1;c.beginPath()
                            for(let j=-16;j<=16;j++){c.moveTo(x+j*w*.02,h*.68);c.lineTo(x+j*w*.08,h)}
                            for(let j=1;j<=11;j++){let z=h*(.68+.32*j*j/121);c.moveTo(0,z);c.lineTo(w,z)}
                            c.stroke()
                            c.translate(x,y)
                            for(const scale of [1, .94,.75]){
                                c.beginPath();c.arc(0,0,r*scale,0,Math.PI*2);c.lineWidth=scale===1?9:1;c.stroke()
                            }
                            c.lineWidth=1.4;c.beginPath()
                            for(let j=0;j<100;j++){
                                c.moveTo(0,-r);c.lineTo(0,-r*(j%5?.978:.916));c.rotate(Math.PI/50)
                            }
                            c.globalAlpha=.6;c.stroke()
                            c.save();c.scale(1,.18);c.beginPath();c.arc(0,r*5.4,r*1.09,0,Math.PI*2);c.stroke();c.restore()
                            c.strokeStyle="#81dddb";c.lineWidth=2
                            for(let j=0;j<4;j++){c.beginPath();c.arc(0,0,r*.78,.16,1.42);c.stroke();c.rotate(Math.PI/2)}
                        }
                    }
                    Flickable {
                        id:viewport
                        visible:photo.ready;anchors.fill:parent;clip:true
                        interactive:root.enlarged;boundsBehavior:Flickable.StopAtBounds
                        contentWidth:root.enlarged?width*2:width
                        contentHeight:root.enlarged?height*2:height
                        onContentWidthChanged:contentX=(contentWidth-width)/2
                        onContentHeightChanged:contentY=(contentHeight-height)/2
                        Image {
                            id:photo;objectName:"organismPhoto"
                            readonly property bool ready:status===Image.Ready
                            width:viewport.contentWidth;height:viewport.contentHeight
                            fillMode:Image.PreserveAspectFit;asynchronous:true;cache:false
                            sourceSize.width:root.enlarged?1600:864
                            source:root.frame.file||""
                        }
                        TapHandler {onDoubleTapped:root.enlarged=!root.enlarged}
                    }
                    Rectangle {
                        visible:photo.ready && !root.enlarged;anchors.fill:parent
                        gradient:Gradient {
                            GradientStop {position:0;color:"#f0050a11"}
                            GradientStop {position:.28;color:"#00050a11"}
                            GradientStop {position:.70;color:"#00050a11"}
                            GradientStop {position:1;color:"#fc050a11"}
                        }
                    }
                    Column {
                        visible:!root.enlarged || !photo.ready
                        width:parent.width-24;x:12;y:root.compact?6:14;spacing:3
                        Line { text:root.has?(root.body.name||root.shortName(root.body)):root.dataSet.system||"Journal";width:parent.width;color:FlightTheme.muted;size:13 }
                        RowLayout {
                            width:parent.width
                            Line {objectName:"scienceSpecies";text:root.candidate.name||root.genusText()|| (root.has?qsTranslate("FlightScience", "Species unknown"):qsTranslate("FlightScience", "System overview"));strong:true;size:root.compact?18:26;Layout.fillWidth:true;fontSizeMode:Text.HorizontalFit;minimumPixelSize:13}
                            Line {visible:(!root.compact || root.surface) && !!root.candidate.base_cr;text:root.num(root.candidate.base_cr," CR");strong:true;size:root.compact?13:17}
                        }
                        Line {text:root.surface && root.candidate.stage?("ScanOrganic · "+(root.candidate.variant_name||root.candidate.species_name||qsTranslate("FlightScience", "Journal species"))):root.surface && root.candidate.genusOnly?qsTranslate("FlightScience", "DSS · genus only"):!root.has?root.empty:root.candidate.observed?qsTranslate("FlightScience", "Species recorded in Journal"):(root.candidate.name?qsTranslate("FlightScience", "Candidate species"):qsTranslate("FlightScience", "No prediction"))+(root.genera.length?qsTranslate("FlightScience", " · genera refined by DSS"):qsTranslate("FlightScience", " · from FSS"));color:FlightTheme.caution;width:parent.width;size:13}
                    }
                    Column {
                        visible:!root.surface
                        anchors.centerIn:parent;spacing:1
                        Line { text:root.has?root.num(root.body.signals):root.num(root.dataSet.scanned);size:Math.min(68,scene.height*.125);strong:true;font.family:FlightTheme.digits;anchors.horizontalCenter:parent.horizontalCenter }
                        Caption { text:root.has?qsTranslate("FlightScience", "BIOLOGICAL SIGNALS"):qsTranslate("FlightScience", "BODIES");size:root.compact?10:13;anchors.horizontalCenter:parent.horizontalCenter }
                    }
                    Column {
                        visible:root.surface && !photo.ready
                        anchors.centerIn:parent;spacing:root.compact?4:10;width:parent.width*.86
                        Caption {anchors.horizontalCenter:parent.horizontalCenter;text:photo.status===Image.Loading?qsTranslate("FlightScience", "LOADING IMAGE"):photo.status===Image.Error?qsTranslate("FlightScience", "IMAGE UNAVAILABLE"):qsTranslate("FlightScience", "NO IMAGE FOR THIS SPECIES");size:root.compact?11:13}
                        Txt {text:root.candidate.appearance||qsTranslate("FlightScience", "Species not yet identified");width:parent.width;strong:true;size:root.compact?15:21;color:FlightTheme.paper;horizontalAlignment:Text.AlignHCenter}
                    }
                    RowLayout {
                        anchors.left:parent.left;anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.margins:10;anchors.bottomMargin:photo.ready?credits.height+5:10
                        visible:!root.enlarged
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:1
                            Caption {text:qsTranslate("FlightScience", "HABITAT");size:11}
                            Line {text:root.environment();size:13;strong:true;Layout.fillWidth:true}
                        }
                        ColumnLayout {
                            spacing:1
                            Caption {text:root.compact?qsTranslate("FlightScience", "SAMPLES"):qsTranslate("FlightScience", "SAMPLE DISTANCE");size:11}
                            Line {text:root.num(root.candidate.distance_m,qsTranslate("FlightScience", " m"));size:13;strong:true;Layout.alignment:Qt.AlignRight}
                        }
                    }
                    Rectangle {
                        id:credits
                        visible:photo.ready
                        color:"#dc050a11";height:width<580?36:25;anchors.bottom:parent.bottom;width:parent.width
                        Line {
                            anchors.fill:parent;anchors.leftMargin:9;anchors.rightMargin:9
                            objectName:"photoCredit";size:root.compact?12:13;color:FlightTheme.paper
                            maximumLineCount:2;minimumPixelSize:11;fontSizeMode:Text.HorizontalFit
                            text:(root.frame.colour?(root.frame.exact?"":qsTranslate("FlightScience", "Example · "))+root.frame.colour+"  /  ":"")+
                                 (root.frame.author||"")+" · EDAstro"+(credits.width<580?"\n":" · ")+
                                 (root.frame.permission||"")+" · © Frontier Developments plc"
                        }
                        HoverHandler {id:creditHover}
                        ToolTip.visible:creditHover.hovered;ToolTip.delay:200
                        ToolTip.text:(root.frame.title||"")+" · "+(root.frame.author||"")+"\n"+(root.frame.source||"")+
                            "\n"+(root.frame.permission||"")+" · https://creativecommons.org/licenses/by-nc-sa/3.0/"+
                            "\nAssets borrowed from Elite Dangerous, with permission of Frontier Developments plc"
                    }
                }
                Note {visible:!!root.frame.file && !!root.candidate.appearance;text:qsTranslate("FlightScience", "Traits  ·  ")+(root.candidate.appearance||"");size:root.compact?12:14}
                Note {visible:root.surface && !!root.candidate.habitat;text:qsTranslate("FlightScience", "Habitat  ·  ")+(root.candidate.habitat||"");size:root.compact?12:14}
                RowLayout {
                    Layout.fillWidth:true
                    Line {text:root.surface?(root.candidate.state==="complete"?qsTranslate("FlightScience", "Collected"):(root.body.skipped_genera||[]).includes(root.candidate.genus)?qsTranslate("FlightScience", "Skipped"):root.candidate.current?qsTranslate("FlightScience", "Current sample"):qsTranslate("FlightScience", "Surface search")):root.has?(root.genusText()||qsTranslate("FlightScience", "Use DSS to identify genera")):root.counter;color:FlightTheme.muted;Layout.fillWidth:true}
                    FlightButton { objectName:"nextSpecies";visible:root.candidates.length>1;text:(root.species+1)+" / "+root.candidates.length+"  ›";hint:qsTranslate("FlightScience", "Next possible species");onClicked:root.species=(root.species+1)%root.candidates.length }
                    FlightButton { objectName:"scienceAtlas";glyph:"planet";text:qsTranslate("FlightScience", "Atlas");enabled:!!root.address;onClicked:{
                        const query={system_address:root.address}
                        if(root.has)query.body_id=root.body.body_id
                        root.atlasRequested(query)
                    }}
                }
            }
        }
        FlightSurface {
            visible:root.surface && root.has;Layout.fillHeight:true;Layout.preferredWidth:Math.max(234,root.width*.26)
            compact:root.compact;sample:root.candidate;body:root.body;active:root.flight.active===true
            onOverview:{root.surface=false;root.species=0}
        }
        FlightFrame {
            visible:!root.surface || !root.has
            Layout.fillHeight:true;Layout.preferredWidth:Math.max(234,root.width*.26)
            ColumnLayout {
                anchors.fill:parent;anchors.margins:root.compact?10:16;spacing:9
                RowLayout {
                    Layout.fillWidth:true
                    Caption {text:qsTranslate("FlightScience", "NEXT ACTION");Layout.fillWidth:true;size:root.compact?12:14}
                    Line {text:root.body.dss?"DSS":"FSS";color:FlightTheme.good;size:12;strong:true}
                }
                Flickable {
                    Layout.fillWidth:true;Layout.fillHeight:true;clip:true;contentWidth:width;contentHeight:action.implicitHeight
                    boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
                    ColumnLayout {
                        id:action;width:parent.width-6;spacing:root.compact?6:10
                        Rectangle {
                            Layout.fillWidth:true;implicitHeight:summary.implicitHeight+16;color:Qt.rgba(FlightTheme.ink.r,FlightTheme.ink.g,FlightTheme.ink.b,.07)
                            Rectangle {width:2;height:parent.height;color:FlightTheme.ink}
                            ColumnLayout {
                                id:summary;x:10;y:8;width:parent.width-18;spacing:4
                                Line { text:root.has?root.range():root.counter;size:root.compact?20:26;strong:true;Layout.fillWidth:true;fontSizeMode:Text.HorizontalFit;minimumPixelSize:14 }
                                Note { text:root.estimate.covered?qsTranslate("FlightScience", "Estimated base · ")+root.estimate.covered+qsTranslate("FlightScience", " of ")+root.estimate.slots+qsTranslate("FlightScience", " · excluding bonuses"):root.has?qsTranslate("FlightScience", "Insufficient data for estimate"):root.empty;size:13 }
                                Line { text:root.num(root.dataSet.bio_bodies)+"  ·  "+root.num(root.dataSet.signals,qsTranslate("FlightScience", " bio"));size:19;strong:true;color:FlightTheme.bright }
                                Note {text:qsTranslate("FlightScience", "System bodies and signals");size:13}
                            }
                        }
                        Caption {visible:root.has;text:root.shortName(root.body)+"  ·  "+root.num(root.body.arrival_ls,qsTranslate("FlightScience", " ls"));Layout.fillWidth:true}
                        Note {text:!root.has?(root.dataSet.state==="empty"?qsTranslate("FlightScience", "Clear to move on"):qsTranslate("FlightScience", "Scan system with FSS")):root.body.landable!==true?qsTranslate("FlightScience", "Check landing"):root.body.dss?qsTranslate("FlightScience", "Compare species values"):qsTranslate("FlightScience", "Check signals with DSS");size:root.compact?17:21;strong:true;color:FlightTheme.paper}
                        Note { visible:root.has;text:(root.body.reason||"")+(root.body.travel==="far" && root.body.rank!==3?qsTranslate("FlightScience", " · long flight"):"") }
                        FlightButton {
                            objectName:"scienceGuide";Layout.fillWidth:true;implicitHeight:46
                            visible:root.has;enabled:root.flight.active===true && (root.body.landable===true || selected)
                            selected:root.target===root.body.body_id
                            text:selected?qsTranslate("FlightScience", "Clear target"):qsTranslate("FlightScience", "Go to target")
                            contentItem:Line { text:parent.text;horizontalAlignment:Text.AlignHCenter;strong:true }
                            background:FlightFrame {arrow:true;cut:15;selected:true;focused:parent.visualFocus;lit:parent.hovered}
                            onClicked:panel.selectScienceBody(root.address,selected?"":root.body.body_id)
                        }
                        Note {visible:root.has && root.target===root.body.body_id;text:qsTranslate("FlightScience", "HUD target set · select body in game");color:FlightTheme.good}
                        Rule {visible:root.has}
                        Note {visible:root.has;text:(root.body.kind==="moon"?qsTranslate("FlightScience", "Moon · "):"")+(({"Icy body":qsTranslate("FlightScience", "Icy body"),"Rocky body":qsTranslate("FlightScience", "Rocky body"),"High metal content body":qsTranslate("FlightScience", "High metal content body"),"Rocky ice body":qsTranslate("FlightScience", "Rocky ice body")})[root.body.subtype]||root.body.subtype||qsTranslate("FlightScience", "Unknown type"))+"  ·  "+(typeof root.body.gravity_g==="number"?root.body.gravity_g.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",3)+" g":"—")+"  ·  "+root.num(root.body.temperature_k," K");color:FlightTheme.paper}
                        Note {visible:root.has;text:qsTranslate("FlightScience", "Landing  ")+root.flag(root.body.landable)+qsTranslate("FlightScience", "   ·   First Footfall already claimed  ")+root.flag(root.body.footfalled)}
                        Note {visible:root.has;text:qsTranslate("FlightScience", "Previously discovered  ")+root.flag(root.body.discovered)+qsTranslate("FlightScience", "   ·   Previously mapped  ")+root.flag(root.body.mapped)}
                        Note {visible:typeof root.body.probes==="number";text:qsTranslate("FlightScience", "Probes  ")+root.num(root.body.probes)+qsTranslate("FlightScience", "   ·   Target  ")+root.num(root.body.efficiency_target)}
                        Note {visible:root.has && !!root.body.previous_visit;text:qsTranslate("FlightScience", "Previous visit · verify in FSS");color:FlightTheme.caution}
                        Note {visible:root.has && root.genera.length>0;text:qsTranslate("FlightScience", "DSS genera · ")+root.genusText()}
                        Repeater {
                            model:root.body.observations||[]
                            Note {required property var modelData;text:qsTranslate("FlightScience", "Journal · ")+(modelData.species_name||modelData.species||qsTranslate("FlightScience", "Species unknown"))+" · "+(modelData.variant_name||modelData.variant||qsTranslate("FlightScience", "Variant unknown"));color:FlightTheme.good}
                        }
                        Note {visible:root.details;text:"Journal · "+Theme.observationTime(root.body.source_time||root.dataSet.source_time)+qsTranslate("FlightScience", "\nEDEXO 571ee1a · bahuckel · CC BY-NC-SA 3.0\nPartial habitat check. Range covers matching species, one per genus. Payout and first sale bonus unconfirmed.")}
                        Repeater {
                            model:root.details?root.candidates:[]
                            FlightButton { required property int index;required property var modelData;Layout.fillWidth:true;typeSize:12;text:modelData.name;selected:index===root.species;onClicked:root.species=index }
                        }
                    }
                }
                Rule {}
                FlightButton {text:root.details?qsTranslate("FlightScience", "Collapse"):qsTranslate("FlightScience", "Species and value");glyph:"info";onClicked:root.details=!root.details}
            }
        }
    }
}
