import QtQuick
import QtQuick.Controls.Basic
import "."

Item {
    id:rootMedia
    objectName:"mediaPage"
    property int tab:0
    property int period:2
    property string anchor:""
    property string section:"tracks"
    property string mode:"summary"
    property var filters:({})
    property string caption:""
    property int offset:0
    property var stack:[]
    property var library:({})
    property var musicSnapshot:({})
    property real musicScroll:0
    property real keepHeight:0
    property int requestedRevision:-1
    property string requestedDate:""
    property var session:panel.media.state
    property string notice:""
    property bool loading:false
    property bool testing:false
    property int chapter:0
    property var years:[]
    readonly property bool story:tab===1 && mode==="year"
    readonly property bool narrow:surface.width<860
    readonly property color ink:Theme.warm?"#ffb355":"#90dfff"
    // All content uses the same logical coordinates as the shell. Qt applies
    // device DPI and Main applies the user's zoom exactly once.
    readonly property real gutter:Math.min(48,Math.max(14,Math.round(surface.width*.04)))
    readonly property real headerBottom:narrow?102:66
    readonly property real availableHeight:Math.max(0,(viewport?.height??height)-60)
    readonly property var periods:["day","week","month","year","all"]
    readonly property var titles:[qsTranslate("MediaPage", "Day"),qsTranslate("MediaPage", "Week"),qsTranslate("MediaPage", "Month"),qsTranslate("MediaPage", "Year"),qsTranslate("MediaPage", "All time")]
    implicitHeight:surface.height
    function request() {
        if(testing || tab===2)return
        loading=true
        requestedRevision=session.library??-1
        requestedDate=new Date().toDateString()
        panel.media.send("report",{period:tab===0?"all":story?"year":periods[period],anchor:tab===0?"":anchor,
            section:tab===0?"history":section,filters:tab===0?{}:filters,offset:tab===0?0:offset})
    }
    readonly property var viewport:testing ? null : Window.window?.briefingScroll
    property int restoreScroll:-1
    function scrollTo(y) {
        if(!viewport)return
        // Programmatic contentY bypasses Flickable.StopAtBounds. A position
        // saved in a stacked layout may be past the end after reflow.
        // ColumnLayout updates contentHeight on the next polish. The new
        // page already knows its intrinsic height, including loaded rows.
        const start=rootMedia.mapToItem(viewport.contentItem,0,0).y
        const last=Math.max(0,start+implicitHeight+viewport.pageBottomInset-viewport.height)
        viewport.contentY=Math.max(0,Math.min(y||0,last))
    }
    function choose(index){
        if(index===tab)return
        if(tab===1){musicSnapshot=library;musicScroll=viewport?.contentY||0}
        notice="";restoreScroll=-1
        tab=index
        library=index===1?musicSnapshot:{}
        if(index===1)Qt.callLater(()=>{if(tab===1)scrollTo(musicScroll)})
        else scrollTo()
        request()
    }
    function go(next,list,name,extra){
        stack=stack.concat([{mode,section,caption,filters,offset,period,anchor,scroll:viewport?.contentY||0}])
        keepHeight=0;restoreScroll=-1
        mode=next;section=list;caption=name;filters=Object.assign({},filters,extra||{});offset=0;scrollTo()
        if(story){
            chapter=0;years=library.years||[]
            anchor=(years[0]||new Date().getFullYear())+"-01-01"
        }
        request()
    }
    function back(){
        if(!stack.length)return
        let entry=stack[stack.length-1]
        stack=stack.slice(0,-1)
        keepHeight=0
        mode=entry.mode;section=entry.section;caption=entry.caption;filters=entry.filters
        period=entry.period;anchor=entry.anchor;offset=entry.offset;restoreScroll=entry.scroll;request()
    }
    function periodAt(i,date){
        let next=date||""
        if(period===i && anchor===next)return
        if(viewport && viewport.contentY>0)
            keepHeight=Math.ceil(viewport.contentY+viewport.height)
        period=i;anchor=next;offset=0;request()
    }
    function detail(kind,row){
        var k=kind==="history"?"tracks":kind
        var f={};f[k]=row.track||row.id
        go("detail",k==="artists"?"albums":k==="tracks"?"history":"tracks",row.name,f)
    }
    // The shell destroys its page Loader on navigation. Keep the last
    // music view only for the lifetime of this window, never in preferences.
    function navigation(){
        return {tab,period,anchor,section,mode,filters,caption,offset,stack,keepHeight,chapter,years,
            musicSnapshot:tab===1?library:musicSnapshot,
            musicScroll:tab===1?(viewport?.contentY||0):musicScroll}
    }
    Component.onCompleted:{
        let saved=Window.window?.mediaNavigation
        if(saved){
            Window.window.mediaNavigation=null
            for(let key in saved)rootMedia[key]=saved[key]
            if(tab===1){
                library=musicSnapshot
                Qt.callLater(()=>{if(tab===1)scrollTo(musicScroll)})
            }
        }
        request()
    }
    Connections {
        target:panel.media
        function onResults(result){
            rootMedia.loading=false
            if(!Object.keys(result).length){
                rootMedia.musicSnapshot={}
                rootMedia.musicScroll=0
                rootMedia.keepHeight=0
            }
            if(rootMedia.tab!==2 || !Object.keys(result).length)rootMedia.library=result
            if(rootMedia.restoreScroll>=0){
                let y=rootMedia.restoreScroll
                rootMedia.restoreScroll=-1
                Qt.callLater(()=>rootMedia.scrollTo(y))
            }
        }
        function onFeedback(text){rootMedia.notice=text;if(text)rootMedia.loading=false}
        function onChanged(){
            if(!rootMedia.visible || rootMedia.loading || !rootMedia.Window.window?.visible)return
            const track=(rootMedia.session.source||"")+"/"+(rootMedia.session.title||"")
            if(rootMedia.tab===0 && previous!==track){previous=track;rootMedia.request()}
        }
        property string previous:""
    }
    Timer { interval:15000;running:rootMedia.tab===1 && !rootMedia.story && rootMedia.visible && rootMedia.Window.window?.visible && rootMedia.Window.window.visibility!==Window.Minimized && !rootMedia.testing
        repeat:true
        onTriggered:if(!rootMedia.loading && (rootMedia.requestedRevision!==(rootMedia.session.library??-1)
            || rootMedia.requestedDate!==new Date().toDateString()))rootMedia.request() }
    Item {
        id:surface
        width:Math.min(rootMedia.width,1480)
        anchors.horizontalCenter:parent.horizontalCenter
        height:body.item?.implicitHeight||0
        Loader {
            id:body;width:parent.width;height:parent.height
            sourceComponent:rootMedia.tab===0?now:rootMedia.tab===2?settings:rootMedia.story?storyView:music
        }
        Component {
            id:now
            MediaPlayer {
                session:rootMedia.session
                inset:rootMedia.gutter;available:rootMedia.availableHeight
                headerEdge:rootMedia.headerBottom
                recent:(rootMedia.library.section==="history" ? rootMedia.library.rows||[] : rootMedia.library.history||[]).filter(r=>r.name!==session.title||r.artist!==session.artist)
            }
        }
        Component { id:settings; MediaSettings { controller:rootMedia } }
        Component { id:music; MediaLibrary { controller:rootMedia } }
        Component { id:storyView; MediaYear { controller:rootMedia } }
        Item {
            visible:!rootMedia.story
            id:header
            x:rootMedia.gutter;y:12;width:parent.width-2*x;height:40
            MediaBrand { id:brand;anchors.verticalCenter:parent.verticalCenter;px:header.width<345?11:14 }
            Rectangle {visible:!rootMedia.narrow;x:brand.width+18;width:1;height:28;y:6;color:"#50b7d5e0" }
            Row {
                id:tabs
                x:rootMedia.narrow?0:Math.max(brand.width+30,(parent.width-width)/2)
                y:rootMedia.narrow?44:0;spacing:rootMedia.narrow?0:12
                Repeater {
                    model:[qsTranslate("MediaPage", "Now playing"),qsTranslate("MediaPage", "My music"),qsTranslate("MediaPage", "Settings")]
                    MediaButton {
                        required property int index
                        required property string modelData
                        objectName:"mediaTab"+index
                        flatInk:true;text:modelData;px:header.width<330?12:15
                        width:rootMedia.narrow?header.width*[.39,.31,.30][index]:implicitWidth
                        height:38
                        ink:rootMedia.tab===index?Theme.text:Theme.warm?"#e1cbbb":"#c3d2db"
                        symbol:!rootMedia.narrow && rootMedia.tab===2?["play","media","gear-six"][index]:""
                        onClicked:rootMedia.choose(index)
                        Rectangle {
                            anchors.horizontalCenter:parent.horizontalCenter;y:36;height:3;radius:2;width:parent.width-16
                            color:rootMedia.ink;visible:rootMedia.tab===index
                        }
                    }
                }
            }
            Rectangle { visible:rootMedia.tab!==0;y:rootMedia.headerBottom-header.y-2;height:1;width:parent.width;color:"#40577b88" }
        }
        Rectangle {
            visible:!!rootMedia.notice;anchors.horizontalCenter:parent.horizontalCenter
            y:rootMedia.headerBottom;width:Math.min(600,parent.width-24);height:feedback.implicitHeight+20
            radius:14;color:Theme.raised;border.color:rootMedia.ink
            MediaText { id:feedback;anchors.centerIn:parent;width:parent.width-26;px:15;text:rootMedia.notice;wrapMode:Text.Wrap;horizontalAlignment:Text.AlignHCenter }
            TapHandler { onTapped:rootMedia.notice="" }
            Timer { interval:5500;running:parent.visible;onTriggered:rootMedia.notice="" }
        }
    }
}
