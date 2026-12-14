import QtQuick
import QtQuick.Window
import "media.js" as M

Window {
    id:win
    property bool expanded:false
    property bool example:false
    property real exposure:0
    readonly property bool animate:panel.preferences.mediaMotion && panel.preferences.animations
    signal retired()
    color:"transparent";transientParent:null;visible:false
    flags:Qt.FramelessWindowHint|Qt.Tool|Qt.WindowStaysOnTopHint|(expanded?0:Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput)
    function present(demo) {
        example=demo
        exitAnim.stop()
        if(!visible){ exposure=animate?0:1;show() }
        if(!animate) exposure=1
        else if(exposure<1) enterAnim.restart()
        if(!expanded)timeout.restart()
    }
    onAnimateChanged:if(!animate && visible){
        enterAnim.stop()
        if(exitAnim.running){exitAnim.stop();finish()}
        else exposure=1
    }
    function dismiss(){
        enterAnim.stop()
        if(animate)exitAnim.restart()
        else finish()
    }
    function finish(){ if(expanded)retired();else hide() }
    NumberAnimation { id:enterAnim;target:win;property:"exposure";to:1;duration:win.expanded?290:200;easing.type:Easing.OutCubic }
    NumberAnimation { id:exitAnim;target:win;property:"exposure";to:0;duration:155;easing.type:Easing.InCubic;onFinished:win.finish() }
    onVisibleChanged:if(!visible){ timeout.stop();enterAnim.stop();exitAnim.stop() }
    Timer { id:timeout;interval:(panel.preferences.mediaSeconds||5)*1000;onTriggered:win.dismiss() }
    Shortcut { sequence:"Escape";enabled:win.visible&&win.expanded;onActivated:win.dismiss() }
    Loader {
        active:win.visible
        width:win.expanded?820:368;height:win.expanded?346:90
        transformOrigin:Item.TopRight;x:win.width-width;y:(1-win.exposure)*8
        scale:win.width/width*(win.expanded?.66+.34*win.exposure:1)
        opacity:win.exposure
        sourceComponent: MediaPlayer {
            session:win.example?M.demo():panel.media.state
            demo:win.example;expanded:win.expanded;compact:!win.expanded
        }
    }
}
