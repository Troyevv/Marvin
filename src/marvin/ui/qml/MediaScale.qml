import QtQuick
import QtQuick.Controls.Basic
import "."

Item {
    id:bar
    required property color accent
    property real value:0
    property string bindingKey:""
    property bool segments:false
    property bool wave:false
    readonly property bool dragging:mouse.pressed && !reason && mouse.origin===bindingKey
    readonly property bool preview:wave && (dragging || pending>=0)
    property string reason:""
    property bool passive:false
    property real line:height*.24
    property real pending:-1
    readonly property real shown:dragging
        ? clamp(mouse.mouseX/width) : pending>=0 ? pending : value
    function clamp(f){return Math.min(1,Math.max(0,f))}
    function clearPending(){wheel.stop();expiry.stop();pending=-1}
    onBindingKeyChanged:{mouse.origin="";clearPending()}
    onVisibleChanged:if(!visible)clearPending()
    onReasonChanged:if(reason)clearPending()
    onValueChanged:if(!wheel.running && Math.abs(value-pending)<.005)clearPending()
    Timer { id:expiry;interval:750;onTriggered:bar.clearPending() }
    Timer {
        id:wheel;interval:45
        onTriggered:if(bar.pending>=0 && !bar.reason){bar.setValue(bar.pending);expiry.restart()}
    }
    signal setValue(real fraction)
    activeFocusOnTab:!passive
    Accessible.role:Accessible.Slider
    Accessible.name:(segments?"Громкость приложения":"Перемотка") + (reason?" · "+reason:"")
    Accessible.onIncreaseAction:adjust(1)
    Accessible.onDecreaseAction:adjust(-1)
    function adjust(step){
        if(reason || passive)return
        let target=clamp(shown+step*.025)
        if(segments){pending=target;expiry.stop();wheel.restart()}
        else commit(target)
    }
    function commit(target){
        if(segments || wave){pending=target;expiry.restart()}
        setValue(target)
    }
    Keys.onLeftPressed:adjust(-1)
    Keys.onRightPressed:adjust(1)
    Rectangle { anchors.fill:parent;radius:height/3;color:"transparent";border.width:bar.activeFocus?2:0;border.color:bar.accent }
    Row {
        visible:!bar.wave
        anchors.verticalCenter:parent.verticalCenter;width:parent.width
        spacing:bar.segments?width*.008:0
        Repeater {
            model:bar.wave?0:bar.segments?11:1
            Rectangle {
                required property int index
                height:bar.line;width:bar.segments?(bar.width-10*parent.spacing)/11:bar.width
                radius:height/2;color:"#50626a"
                Rectangle { height:parent.height;radius:height/2;width:parent.width*(bar.segments?Math.max(0,Math.min(1,bar.shown*11-index)):bar.shown);color:bar.accent }
            }
        }
    }
    Rectangle {
        visible:!bar.segments && !bar.passive && !bar.reason && (!bar.wave || mouse.containsMouse || bar.activeFocus)
        z:1
        width:bar.line*2.15;height:width;radius:width/2;x:bar.wave?Math.max(0,Math.min(parent.width-width,parent.width*bar.shown-width/2)):(parent.width-width)*bar.shown
        anchors.verticalCenter:parent.verticalCenter;color:bar.accent;border.color:"white";border.width:Math.max(1,width*.09)
        Rectangle { anchors.fill:parent;anchors.margins:-parent.width*.26;radius:width/2;color:Qt.alpha(bar.accent,.18) }
    }
    MouseArea {
        id:mouse;anchors.fill:parent;hoverEnabled:true;enabled:!bar.passive;preventStealing:bar.wave
        cursorShape:bar.reason?Qt.ForbiddenCursor:Qt.PointingHandCursor
        property string origin:""
        onPressed:{origin=bar.bindingKey;bar.clearPending();bar.forceActiveFocus()}
        onReleased:if(!bar.reason && origin===bar.bindingKey){
            let target=bar.clamp(mouseX/width)
            bar.commit(target)
        }
        onWheel:event=>bar.adjust(event.angleDelta.y>0?1:-1)
    }
    MediaHint { requested:mouse.containsMouse || bar.activeFocus;message:bar.reason }
}
