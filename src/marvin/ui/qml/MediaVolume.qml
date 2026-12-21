import QtQuick
import QtQuick.Window
import "."

Window {
    id:osd
    objectName:"mediaVolumeOSD"
    color:"transparent";transientParent:null;visible:false
    flags:Qt.FramelessWindowHint|Qt.Tool|Qt.WindowStaysOnTopHint|Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput
    property int level:0
    property bool muted:false
    property bool system:false
    property bool switching:false
    property real exposure:0
    readonly property bool motion:panel.preferences.animations && panel.preferences.mediaMotion && !panel.media.reducedMotion
    function present(value,silent,endpoint){
        if(visible && system===endpoint && level===value && muted===silent)return
        switching=system!==endpoint
        system=endpoint
        level=value
        muted=silent
        switching=false
        if(!visible){
            exposure=motion?0:1
            show()
            if(motion)rise.start()
        } else if(fall.running){
            fall.stop()
            rise.start()
        }
        if(motion && surface.item)surface.item.pulse()
        deadline.restart()
    }
    function dismiss(){
        if(motion)fall.start()
        else hide()
    }
    onMotionChanged:if(!motion && visible){
        if(fall.running)hide()
        else { rise.stop();exposure=1 }
    }
    onVisibleChanged:if(!visible){
        deadline.stop()
        rise.stop()
        fall.stop()
        exposure=0
    }
    Timer { id:deadline;interval:1500;onTriggered:osd.dismiss() }
    NumberAnimation { id:rise;target:osd;property:"exposure";to:1;duration:190;easing.type:Easing.OutCubic }
    NumberAnimation { id:fall;target:osd;property:"exposure";to:0;duration:175;easing.type:Easing.InCubic;onFinished:osd.hide() }
    Loader {
        id:surface
        active:osd.visible
        width:272;height:56
        transformOrigin:Item.TopLeft;scale:osd.width/width
        y:9*scale*(1-osd.exposure)
        opacity:osd.exposure
        sourceComponent:Item {
            id:face
            objectName:"volumeFace"
            property real fill:osd.level/100
            property real quiet:osd.muted?1:0
            property real kick:0
            readonly property color ink:Qt.tint(scene.accent,Qt.alpha("#ff7873",quiet))
            Behavior on fill { enabled:osd.motion && !osd.switching;NumberAnimation {duration:125;easing.type:Easing.OutCubic} }
            Behavior on quiet { enabled:osd.motion && !osd.switching;NumberAnimation {duration:145;easing.type:Easing.InOutSine} }
            function pulse(){kick=.14;settle.restart()}
            NumberAnimation {id:settle;target:face;property:"kick";to:0;duration:200;easing.type:Easing.OutCubic}
            MediaScene {
                id:scene
                anchors.fill:parent;compact:true;mode:1
                opacity:panel.preferences.mediaOpacity/100
                motion:osd.motion
            }
            Item {
                x:17;y:14;width:28;height:28
                scale:1+face.kick
                Glyph { anchors.fill:parent;symbol:"media-volume";color:face.ink;opacity:1-face.quiet }
                Glyph { anchors.fill:parent;symbol:"media-muted";color:face.ink;opacity:face.quiet }
            }
            MediaText {
                objectName:"volumeContext"
                x:57;y:7;width:144;height:16;px:12;strong:true
                color:Qt.tint(Theme.text,Qt.alpha(face.ink,.55))
                text:(osd.system?"Система":"Медиа")+(osd.muted?" · Без звука":"")
            }
            Item {
                x:58;y:23;width:142;height:24
                Repeater {
                    model:29
                    Rectangle {
                        required property int index
                        readonly property real part:Math.max(0,Math.min(1,face.fill*29-index))
                        readonly property real peak:Math.max(0,1-Math.abs(face.fill*29-index-.5)/3)
                        x:5*index;width:3;radius:1.5
                        height:5+(1-face.quiet)*(6+3*Math.sin(index*.48)+8*peak+face.kick*24*part)
                        anchors.verticalCenter:parent.verticalCenter
                        color:Qt.alpha(face.ink,.24)
                        Rectangle {
                            width:parent.width*parent.part;height:parent.height;radius:1.5
                            opacity:1-.58*face.quiet
                            color:Qt.tint(face.ink,Qt.rgba(1,1,1,.75*parent.peak))
                        }
                    }
                }
            }
            MediaText {
                x:207;y:12;width:49;height:32;px:16;strong:true
                horizontalAlignment:Text.AlignHCenter
                font.features:{"tnum":1}
                text:osd.level+"%"
                color:Qt.tint(Theme.text,Qt.alpha(face.ink,.72*face.quiet))
            }
        }
    }
}
