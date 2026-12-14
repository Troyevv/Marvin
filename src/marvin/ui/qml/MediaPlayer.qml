import QtQuick
import QtQuick.Controls.Basic
import "media.js" as M
import "."

Item {
    id:player
    objectName:"mediaSurface"
    required property var session
    property bool demo:false
    property real inset:0
    property real headerEdge:0
    property real available:0
    readonly property real room:width-2*inset
    readonly property bool stacked:page && room<670
    readonly property bool shortPage:page && !stacked && available<680
    readonly property real gap:shortPage?14:28
    readonly property real artSize:stacked?Math.min(room,264):Math.min(shortPage?268:368,Math.round(room*.34))
    readonly property real contentTop:headerEdge+gap
    readonly property real heroBottom:stacked?info.y+info.height:contentTop+Math.max(artSize,info.height)
    implicitHeight:page?historyGrid.y+Math.max(86,historyGrid.implicitHeight)+gap+8:0
    property string description:""
    function describe(track,artist,album){
        if(compact || demo)return
        description=[track,artist,album].filter(Boolean).join("\n")
        full.open()
    }
    MediaPopup {
        id:full;objectName:"trackInfo";trigger:player;accent:player.ink;centered:true
        preferredWidth:560;preferredHeight:details.implicitHeight+padding*2
        onOpened:reader.contentY=0
        contentItem:Flickable {
            id:reader;objectName:"trackInfoScroll";clip:true
            contentWidth:width;contentHeight:details.implicitHeight
            boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:ScrollBar {}
            MediaText {
                id:details;width:reader.width-12;px:16
                text:player.description;wrapMode:Text.Wrap;elide:Text.ElideNone
            }
        }
    }
    property bool compact:false
    property bool expanded:false
    property var recent:[]
    readonly property bool page:!compact && !expanded
    readonly property bool motion:panel.preferences.animations && panel.preferences.mediaMotion
    readonly property bool active: visible && !!Window.window?.visible && Window.window.visibility!==Window.Minimized
    readonly property bool live:!!session.source
    readonly property string track:session.title || (live?qsTranslate("MediaPlayer", "Untitled"):qsTranslate("MediaPlayer", "No active media session"))
    readonly property bool playing:!!session.playing
    readonly property real u:page?(shortPage?.60:.66):expanded?.51:.393
    readonly property color ink:scene.accent
    readonly property string reason:qsTranslate("MediaPlayer", "Player does not support this action")
    readonly property string mixer:session.volumeReason || qsTranslate("MediaPlayer", "Could not identify a unique app audio session")
    readonly property string bindingKey:(session.source||"")+"/"+(session.token||"")
    property double now:Date.now()
    readonly property var point:session.position==null?null:Math.min(session.duration||Infinity,session.position+
        (playing && session.stamp?Math.max(0,now-session.stamp)*(session.rate||1):0))
    function can(k){return (session.caps||[]).includes(k)}
    function command(k,value){ if(!demo)panel.media.send(k,{value:value||0}) }
    onSessionChanged:now=Date.now()
    Timer { interval:250;repeat:true;running:player.active && player.playing && !!player.session.stamp && player.session.position!=null;onTriggered:player.now=Date.now() }
    MediaScene { id:scene;anchors.fill:parent;opacity:player.page?1:panel.preferences.mediaOpacity/100;tones:player.session.tones || {};compact:player.compact;player:player.expanded }
    MediaCover {
        id:art;visible:player.live;cover:player.session.cover||""
        objectName:"mediaArtwork";width:player.page?player.artSize:player.expanded?302:70
        x:player.page?(player.stacked?(parent.width-width)/2:player.inset):player.expanded?28:17
        y:player.page?player.contentTop+(player.stacked?0:Math.max(0,(info.height-height)/2)):player.expanded?22:10
    }
    MediaBrand { visible:player.expanded;x:350;y:32;px:13 }
    MediaSource {
        visible:!player.compact && choices.length>0;session:player.session;demo:player.demo;accent:player.ink
        x:player.page?parent.width-player.inset-width:618;y:player.page?15:29
        width:player.page?Math.min(162,Math.max(96,player.room-188)):116;height:player.page?34:29;px:player.page?14:12
    }
    MediaButton { visible:player.expanded;x:748;y:29;width:40;height:29;text:"Esc";px:12;accent:player.ink;onClicked:panel.media.toggle() }
    MediaText {
        visible:!player.live;anchors.horizontalCenter:parent.horizontalCenter;y:player.page?(player.headerEdge+player.heroBottom-height)/2:(parent.height-height)/2;width:parent.width*.90;horizontalAlignment:Text.AlignHCenter
        text:player.session.error||player.track;px:player.compact?16:player.expanded?27:28;strong:true;wrapMode:Text.Wrap
    }
    Item {
        id:info;objectName:"mediaControls";visible:player.live
        readonly property real slotWidth:player.stacked?player.room:player.room-art.width-player.inset
        width:player.page?Math.min(820,slotWidth):player.expanded?433:203
        height:player.page?450*player.u:player.expanded?250:62
        x:player.page?parent.width-player.inset-(slotWidth+width)/2:player.expanded?351:110
        y:player.page?player.contentTop+(player.stacked?art.height+20:Math.max(0,(art.height-height)/2)):player.expanded?65:14
        MediaText {
            id:title;objectName:"mediaTrackTitle"
            width:parent.width;height:player.compact?24:87*player.u;px:player.compact?21:74*player.u
            strong:true;font.letterSpacing:player.compact?.4:3*player.u;font.capitalization:player.compact?Font.MixedCase:Font.AllUppercase
            text:player.track;fontSizeMode:Text.Fit;minimumPixelSize:player.compact?16:player.page?19:16
            maximumLineCount:player.compact?1:2;wrapMode:player.compact?Text.NoWrap:Text.Wrap
        }
        MediaText {
            y:player.compact?24:90*player.u;px:player.compact?14:40*player.u;width:parent.width
            height:player.compact?20:49*player.u;fontSizeMode:Text.Fit;minimumPixelSize:player.page?15:12
            text:player.session.artist||""
        }
        MediaText {
            objectName:"mediaAlbum";visible:!player.compact;y:140*player.u;px:31*player.u;color:player.ink;width:parent.width
            height:48*player.u;fontSizeMode:Text.Fit;minimumPixelSize:player.page?14:12
            text:player.session.album||""
        }
        MouseArea {
            id:metadata;objectName:"openTrackInfo"
            visible:!player.compact && !player.demo;width:parent.width;height:191*player.u
            cursorShape:Qt.PointingHandCursor
            activeFocusOnTab:true
            Accessible.role:Accessible.Button;Accessible.name:qsTranslate("MediaPlayer", "Track information")
            function showInfo(){player.describe(player.track,player.session.artist,player.session.album)}
            onClicked:showInfo()
            Keys.onReturnPressed:showInfo()
            Accessible.onPressAction:showInfo()
        }
        MediaScale {
            id:seek;bindingKey:player.bindingKey;objectName:"mediaSeek";width:parent.width;y:player.compact?47:205*player.u;height:player.compact?14:42*player.u
            line:player.compact?4:9*player.u;accent:player.ink;passive:player.compact
            visible:!!player.session.duration && player.point!=null
            value:visible?Math.min(1,player.point/player.session.duration):0
            reason:player.can("seek")?"":player.reason
            onSetValue:f=>player.command("seek",100*f)
        }
        MediaText { objectName:"mediaClock";visible:!player.compact;y:243*player.u;px:22*player.u;text:M.clock(player.point);font.features:{"tnum":1} }
        MediaText { visible:!player.compact;y:243*player.u;px:22*player.u;anchors.right:parent.right;text:M.clock(player.session.duration);font.features:{"tnum":1} }
        MediaText { visible:!seek.visible && !player.compact;y:211*player.u;px:23*player.u;text:qsTranslate("MediaPlayer", "Position unavailable");color:Theme.muted }
        Row {
            visible:!player.compact
            anchors.horizontalCenter:parent.horizontalCenter;y:285*player.u
            readonly property real diameter:Math.min(98*player.u,info.width/5.6)
            spacing:Math.min(52*player.u,(info.width-5*diameter)/4)
            Repeater {
                model:["shuffle","previous",player.playing?"pause":"play","next","repeat"]
                MediaButton {
                    required property int index
                    required property string modelData
                    readonly property bool on:index===0?!!player.session.shuffle:index===4?!!player.session.repeat:false
                    objectName:"mediaTransport"+index;width:parent.diameter;height:width
                    accent:player.ink;circle:index===2;flatInk:!circle
                    symbol:"media-"+modelData;iconSize:Math.min((circle?44:39)*player.u,width*.62)
                    ink:on?accent:Theme.warm?"#fff1df":"#f3fcff"
                    hint:[qsTranslate("MediaPlayer", "Shuffle"),qsTranslate("MediaPlayer", "Previous track"),player.playing?qsTranslate("MediaPlayer", "Pause"):qsTranslate("MediaPlayer", "Play"),qsTranslate("MediaPlayer", "Next track"),qsTranslate("MediaPlayer", "Repeat")][index]
                    reason:player.can(modelData) || (circle && player.can("toggle"))?"":player.reason
                    onClicked:if(!reason)player.command(player.can(modelData)?modelData:"toggle")
                    Rectangle { visible:parent.on;anchors.horizontalCenter:parent.horizontalCenter;y:parent.height*.76;width:10*player.u;height:width;radius:width/2;color:player.ink }
                    MediaText { visible:index===4 && player.session.repeat===1;anchors.centerIn:parent;text:"1";px:16*player.u;color:player.ink }
                }
            }
        }
        Item {
            id:mixerRow
            visible:!player.compact;width:player.page?Math.min(580,parent.width):parent.width
            anchors.horizontalCenter:parent.horizontalCenter;y:394*player.u;height:52*player.u
            readonly property real start:player.page?48:124*player.u
            readonly property real end:player.page?width-58:694*player.u
            MediaButton {
                flatInk:true;x:player.page?0:38*player.u;width:62*player.u;height:parent.height;symbol:player.session.muted?"media-muted":"media-volume"
                iconSize:36*player.u;hint:player.session.muted?qsTranslate("MediaPlayer", "Unmute"):qsTranslate("MediaPlayer", "Mute")
                accent:player.ink;reason:player.session.volume==null?player.mixer:""
                onClicked:if(!reason)player.command("mute",player.session.muted?0:1)
            }
            MediaScale {
                id:volumeControl;bindingKey:player.bindingKey;objectName:"mediaVolume";x:mixerRow.start;width:mixerRow.end-x;height:parent.height;segments:true;accent:player.ink
                visible:player.session.volume!=null;line:10*player.u;value:(player.session.volume||0)/100;opacity:player.session.muted?.52:1
                reason:player.session.volume==null?player.mixer:"";onSetValue:f=>player.command("volume",Math.round(f*100))
            }
            MediaText {
                x:mixerRow.start;width:mixerRow.end-x;height:parent.height
                visible:player.session.volume==null;text:player.mixer
                px:19*player.u;wrapMode:Text.WordWrap;maximumLineCount:2
            }
            MediaText { x:player.page?mixerRow.end+10:740*player.u;px:23*player.u;height:parent.height;text:player.session.volume==null?"—":Math.round(volumeControl.shown*100)+"%";font.features:{"tnum":1} }
        }
    }
    Row {
        visible:player.compact;x:327;y:44;spacing:3;height:30
        Repeater {
            model:player.compact?3:0
            Rectangle {
                required property int index
                anchors.verticalCenter:parent.verticalCenter;width:4;height:12+index*3;radius:2;color:player.ink
                SequentialAnimation on height {
                    running:player.compact&&player.active&&player.motion&&player.playing;loops:Animation.Infinite;alwaysRunToEnd:false
                    NumberAnimation { to:22-3*index;duration:320+index*114;easing.type:Easing.InOutSine }
                    NumberAnimation { to:8+index;duration:280+index*95;easing.type:Easing.InOutSine }
                }
            }
        }
    }
    MediaText { visible:player.compact&&!player.playing;x:313;y:20;px:11;text:qsTranslate("MediaPlayer", "Pause") }
    MediaText { visible:player.page;x:player.inset;y:player.heroBottom+player.gap;px:24;strong:true;text:qsTranslate("MediaPlayer", "Recent") }
    MediaText {
        visible:player.page&&!player.recent.length;x:player.inset;y:historyGrid.y;px:17;width:player.room
        wrapMode:Text.Wrap;color:Theme.muted;text:player.session.collecting===false?qsTranslate("MediaPlayer", "History collection off"):qsTranslate("MediaPlayer", "Your recent tracks will appear here")
    }
    FontMetrics { id:recentMetrics;font.family:Theme.family;font.bold:true;font.pixelSize:15 }
    Grid {
        id:historyGrid;objectName:"mediaRecent"
        readonly property bool longer:player.page && player.recent.slice(0,5).some(t=>
            recentMetrics.advanceWidth(t.name||"")>192 || recentMetrics.advanceWidth(t.artist||"")>152)
        readonly property real cellHeight:longer?108:96
        readonly property int lines:Math.max(1,Math.min(3,Math.floor((player.available-y-player.gap-8+spacing)/(cellHeight+spacing))))
        readonly property var items:player.page?player.recent.slice(0,Math.max(4,columns*lines)):[]
        columns:Math.max(1,Math.min(player.recent.length,longer?3:5,Math.floor((player.room+spacing)/(longer?420:232))))
        visible:player.page;x:player.inset;y:player.heroBottom+player.gap+43;spacing:14
        Repeater {
            model:historyGrid.items
            Item {
                required property var modelData
                required property int index
                objectName:"mediaRecent"+index
                width:(player.room-(historyGrid.columns-1)*historyGrid.spacing)/historyGrid.columns
                height:historyGrid.cellHeight
                MediaCover { id:thumb;width:Math.min(96,parent.width*.42);anchors.verticalCenter:parent.verticalCenter;cover:modelData.cover||"" }
                Column {
                    x:thumb.width+12;width:parent.width-x;anchors.verticalCenter:parent.verticalCenter;spacing:4
                    MediaText {
                        width:parent.width;px:15;strong:true;text:modelData.name||""
                        maximumLineCount:3;wrapMode:Text.Wrap
                    }
                    MediaText {
                        width:parent.width;px:14;text:modelData.artist||"";color:Theme.muted
                        maximumLineCount:2;wrapMode:Text.Wrap
                    }
                }
                MouseArea {
                    anchors.fill:parent;cursorShape:Qt.PointingHandCursor;activeFocusOnTab:true
                    Accessible.role:Accessible.Button;Accessible.name:modelData.name||""
                    function showInfo(){player.describe(modelData.name,modelData.artist,modelData.album)}
                    onClicked:showInfo()
                    Keys.onReturnPressed:showInfo()
                    Accessible.onPressAction:showInfo()
                }
            }
        }
    }
}
