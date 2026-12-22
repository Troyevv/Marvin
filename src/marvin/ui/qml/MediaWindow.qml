import QtQuick
import QtQuick.Window
import "media.js" as M

Window {
    id:win
    property bool expanded:false
    property bool example:false
    property bool closing:false
    property real exposure:0
    readonly property bool animate:panel.preferences.mediaMotion && panel.preferences.animations
    readonly property int anchor:panel.preferences.mediaToastAnchor
    signal retired()
    color:"transparent";transientParent:null;visible:false
    flags:Qt.FramelessWindowHint|Qt.Tool|Qt.WindowStaysOnTopHint|(expanded?0:Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput)
    function present(demo) {
        example=demo
        closing=false
        exitAnim.stop()
        if(!visible){ exposure=animate?0:1;show() }
        if(!expanded){
            timeout.restart()
            return
        }
        if(!animate) exposure=1
        else if(exposure<1) enterAnim.restart()
    }
    onAnimateChanged:if(expanded && !animate && visible){
        enterAnim.stop()
        if(exitAnim.running){exitAnim.stop();finish()}
        else exposure=1
    }
    function dismiss(){
        if(!visible || closing)return
        timeout.stop()
        if(!expanded){closing=true;return}
        enterAnim.stop()
        if(animate)exitAnim.restart()
        else finish()
    }
    function finish(){ if(expanded)retired();else hide() }
    NumberAnimation { id:enterAnim;target:win;property:"exposure";to:1;duration:290;easing.type:Easing.OutCubic }
    NumberAnimation { id:exitAnim;target:win;property:"exposure";to:0;duration:155;easing.type:Easing.InCubic;onFinished:win.finish() }
    onVisibleChanged:if(!visible){ timeout.stop();enterAnim.stop();exitAnim.stop() }
    Timer { id:timeout;interval:(panel.preferences.mediaSeconds||5)*1000;onTriggered:win.dismiss() }
    Shortcut { sequence:"Escape";enabled:win.visible&&win.expanded;onActivated:win.dismiss() }
    Loader {
        id:surface
        active:win.visible
        width:win.expanded?820:368;height:win.expanded?346:90
        transformOrigin:Item.TopRight;x:win.width-width
        readonly property real travel:win.expanded || !win.animate || panel.media.reducedMotion ? 0 : 1-win.exposure
        y:win.expanded ? (1-win.exposure)*8 : (Math.floor(win.anchor/3)-1)*6*travel*scale
        scale:win.width/width*(win.expanded?.66+.34*win.exposure:1)
        opacity:win.exposure
        sourceComponent:win.expanded ? interactive : passive
    }
    Component {
        id:interactive
        MediaPlayer {
            session:win.example?M.demo():panel.media.state
            demo:win.example;expanded:true
        }
    }
    Component {
        id:passive
        MediaToast {
            session:win.example?M.demo():panel.media.compact
            hostWindow:win
            closing:win.closing
            transform:Scale {
                origin.x:win.anchor%3*184
                origin.y:Math.floor(win.anchor/3)*45
                xScale:1-.035*surface.travel
                yScale:1-.105*surface.travel
            }
        }
    }
}
