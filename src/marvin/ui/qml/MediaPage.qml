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
    readonly property bool narrow:width<900 && !story
    readonly property color ink:Theme.warm?"#ffb355":"#90dfff"
    readonly property real factor:width/(narrow?824:1536)
    readonly property var periods:["day","week","month","year","all"]
    readonly property var titles:["День","Неделя","Месяц","Год","Всё время"]
    implicitHeight:factor*surface.height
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
    function scrollTo(y) { if(viewport) viewport.contentY=y||0 }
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
        if(viewport && viewport.contentY>0 && factor>0)
            keepHeight=Math.ceil((viewport.contentY+viewport.height)/factor)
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
            if(rootMedia.tab===0 && previous!==rootMedia.session.title){previous=rootMedia.session.title;rootMedia.request()}
        }
        property string previous:""
    }
    Timer { interval:15000;running:rootMedia.tab===1 && !rootMedia.story && rootMedia.visible && rootMedia.Window.window?.visible && rootMedia.Window.window.visibility!==Window.Minimized && !rootMedia.testing
        repeat:true
        onTriggered:if(!rootMedia.loading && (rootMedia.requestedRevision!==(rootMedia.session.library??-1)
            || rootMedia.requestedDate!==new Date().toDateString()))rootMedia.request() }
    Item {
        id:surface;width:rootMedia.narrow?824:1536;height:body.item?.implicitHeight||1024
        transformOrigin:Item.TopLeft;scale:rootMedia.factor
        Loader {
            id:body;width:parent.width;height:parent.height
            sourceComponent:rootMedia.tab===0?now:rootMedia.tab===2?settings:rootMedia.story?storyView:music
        }
        Component {
            id:now
            MediaPlayer {
                narrow:rootMedia.narrow;session:rootMedia.session
                recent:(rootMedia.library.history||[]).filter(r=>r.name!==session.title||r.artist!==session.artist)
            }
        }
        Component { id:settings; MediaSettings { controller:rootMedia } }
        Component { id:music; MediaLibrary { controller:rootMedia } }
        Component { id:storyView; MediaYear { controller:rootMedia } }
        Item {
            visible:!rootMedia.story
            readonly property bool nowPlaying:rootMedia.tab===0
            x:rootMedia.narrow?29:nowPlaying?82:55;y:rootMedia.narrow?15:nowPlaying?35:18;width:parent.width-2*x;height:60
            MediaBrand { anchors.verticalCenter:parent.verticalCenter;px:parent.nowPlaying?21:20 }
            Rectangle {visible:!rootMedia.narrow;x:332;width:1;height:42;y:9;color:"#50b7d5e0" }
            Row {
                x:rootMedia.narrow?0:365;y:rootMedia.narrow?60:0;spacing:rootMedia.narrow?10:24
                Repeater {
                    model:["Сейчас играет","Моя музыка","Настройки"]
                    MediaButton {
                        required property int index
                        required property string modelData
                        objectName:"mediaTab"+index
                        flatInk:true;text:modelData;px:rootMedia.narrow?27:24
                        ink:rootMedia.tab===index?Theme.text:Theme.warm?"#e1cbbb":"#c3d2db"
                        symbol:!rootMedia.narrow && rootMedia.tab===2?["play","media","gear-six"][index]:""
                        onClicked:rootMedia.choose(index)
                        Rectangle {
                            anchors.horizontalCenter:parent.horizontalCenter;y:54;height:5;radius:3;width:parent.width-24
                            color:rootMedia.ink;visible:rootMedia.tab===index
                        }
                    }
                }
            }
            Rectangle { visible:!parent.nowPlaying && !rootMedia.narrow;y:65;height:1;width:parent.width;color:"#40577b88" }
        }
        Rectangle {
            visible:!!rootMedia.notice;x:rootMedia.narrow?25:335;y:rootMedia.narrow?135:94;width:rootMedia.narrow?774:866;height:62;radius:20;color:Theme.raised;border.color:rootMedia.ink
            MediaText { anchors.centerIn:parent;width:parent.width-38;px:24;text:rootMedia.notice;horizontalAlignment:Text.AlignHCenter }
            TapHandler { onTapped:rootMedia.notice="" }
            Timer { interval:5500;running:parent.visible;onTriggered:rootMedia.notice="" }
        }
    }
}
