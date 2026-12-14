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
    property var session:panel.media.state
    property string notice:""
    property bool loading:false
    property bool testing:false
    property int chapter:0
    property var years:[]
    readonly property bool story:tab===1 && mode==="year"
    readonly property bool narrow:width<765
    readonly property color ink:Theme.warm?"#ffb355":"#90dfff"
    readonly property real factor:width/1536
    readonly property var periods:["day","week","month","year","all"]
    readonly property var titles:["День","Неделя","Месяц","Год","Всё время"]
    implicitHeight:factor*surface.height
    function request() {
        if(testing || tab===2)return
        loading=true
        panel.media.send("report",{period:tab===0?"all":story?"year":periods[period],anchor:tab===0?"":anchor,
            section:tab===0?"history":section,filters:tab===0?{}:filters,offset:tab===0?0:offset})
    }
    function scrollTo(y) { if(typeof scroller!=="undefined") scroller.contentY=y||0 }
    function choose(index){
        if(index===tab && mode==="summary")return
        tab=index;notice="";mode="summary";offset=0;caption="";section="tracks";filters={};stack=[];library={};scrollTo();request()
    }
    function go(next,list,name,extra){
        stack=stack.concat([{mode,section,caption,filters,offset,period,anchor,scroll:typeof scroller!=="undefined"?scroller.contentY:0}])
        mode=next;section=list;caption=name;filters=Object.assign({},filters,extra||{});offset=0;scrollTo()
        if(story){
            chapter=0;years=library.years||[]
            anchor=(years[0]||new Date().getFullYear())+"-01-01"
        }
        request()
    }
    function back(){
        if(!stack.length){choose(1);return}
        let entry=stack[stack.length-1]
        stack=stack.slice(0,-1)
        mode=entry.mode;section=entry.section;caption=entry.caption;filters=entry.filters
        period=entry.period;anchor=entry.anchor;offset=entry.offset;request()
        Qt.callLater(()=>scrollTo(entry.scroll))
    }
    function periodAt(i,date){
        period=i;anchor=date||"";offset=0;request()
    }
    function detail(kind,row){
        var k=kind==="history"?"tracks":kind
        var f={};f[k]=row.track||row.id
        go("detail",k==="artists"?"albums":k==="tracks"?"history":"tracks",row.name,f)
    }
    Component.onCompleted:request()
    Connections {
        target:panel.media
        function onResults(result){rootMedia.loading=false;rootMedia.library=result}
        function onFeedback(text){rootMedia.notice=text;if(text)rootMedia.loading=false}
        function onChanged(){
            if(!rootMedia.visible || rootMedia.loading || !rootMedia.Window.window?.visible)return
            if(rootMedia.tab===0 && previous!==rootMedia.session.title){previous=rootMedia.session.title;rootMedia.request()}
        }
        property string previous:""
    }
    Timer { interval:15000;running:rootMedia.tab===1 && !rootMedia.story && rootMedia.visible && rootMedia.Window.window?.visible && rootMedia.Window.window.visibility!==Window.Minimized && !rootMedia.testing
        repeat:true;onTriggered:if(!rootMedia.loading)rootMedia.request() }
    Item {
        id:surface;width:1536;height:body.item?.implicitHeight||1024
        transformOrigin:Item.TopLeft;scale:rootMedia.factor
        Loader {
            id:body;width:parent.width;height:parent.height
            sourceComponent:rootMedia.tab===0?now:rootMedia.tab===2?settings:rootMedia.story?story:music
        }
        Component {
            id:now
            MediaPlayer {
                session:rootMedia.session
                recent:(rootMedia.library.history||[]).filter(r=>r.name!==session.title||r.artist!==session.artist)
            }
        }
        Component { id:settings; MediaSettings { controller:rootMedia } }
        Component { id:music; MediaLibrary { controller:rootMedia } }
        Component { id:story; MediaYear { controller:rootMedia } }
        Item {
            visible:!rootMedia.story
            readonly property bool nowPlaying:rootMedia.tab===0
            x:nowPlaying?82:55;y:nowPlaying?35:18;width:parent.width-2*x;height:60
            MediaBrand { anchors.verticalCenter:parent.verticalCenter;px:parent.nowPlaying?21:20 }
            Rectangle { x:332;width:1;height:42;y:9;color:"#50b7d5e0" }
            Row {
                x:365;spacing:24
                Repeater {
                    model:["Сейчас играет","Моя музыка","Настройки"]
                    MediaButton {
                        required property int index
                        required property string modelData
                        objectName:"mediaTab"+index
                        flatInk:true;text:modelData;px:rootMedia.narrow?30:24
                        ink:rootMedia.tab===index?Theme.text:Theme.warm?"#e1cbbb":"#c3d2db"
                        symbol:rootMedia.tab===2?["play","media","gear-six"][index]:""
                        onClicked:rootMedia.choose(index)
                        Rectangle {
                            anchors.horizontalCenter:parent.horizontalCenter;y:54;height:5;radius:3;width:parent.width-24
                            color:rootMedia.ink;visible:rootMedia.tab===index
                        }
                    }
                }
            }
            Rectangle { visible:!parent.nowPlaying;y:65;height:1;width:parent.width;color:"#40577b88" }
        }
        Rectangle {
            visible:!!rootMedia.notice;x:335;y:94;width:866;height:62;radius:20;color:Theme.raised;border.color:rootMedia.ink
            MediaText { anchors.centerIn:parent;width:parent.width-38;px:24;text:rootMedia.notice;horizontalAlignment:Text.AlignHCenter }
            TapHandler { onTapped:rootMedia.notice="" }
            Timer { interval:5500;running:parent.visible;onTriggered:rootMedia.notice="" }
        }
    }
}
