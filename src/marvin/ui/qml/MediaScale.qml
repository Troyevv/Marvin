import QtQuick
import QtQuick.Controls.Basic
import "."

Item {
    id:bar
    required property color accent
    property real value:0
    property string bindingKey:""
    property bool segments:false
    property string reason:""
    property bool passive:false
    property real line:height*.24
    property real shown:mouse.pressed && !reason ? Math.min(1,Math.max(0,mouse.mouseX/width)) : value
    signal setValue(real fraction)
    activeFocusOnTab:!passive
    Accessible.role:Accessible.Slider
    Accessible.name:(segments?"Громкость приложения":"Перемотка") + (reason?" · "+reason:"")
    Accessible.onIncreaseAction:adjust(1)
    Accessible.onDecreaseAction:adjust(-1)
    function adjust(step){ if(!reason && !passive)setValue(Math.min(1,Math.max(0,value+step*.025))) }
    Keys.onLeftPressed:adjust(-1)
    Keys.onRightPressed:adjust(1)
    Rectangle { anchors.fill:parent;radius:height/3;color:"transparent";border.width:bar.activeFocus?2:0;border.color:bar.accent }
    Row {
        anchors.verticalCenter:parent.verticalCenter;width:parent.width
        spacing:bar.segments?width*.008:0
        Repeater {
            model:bar.segments?11:1
            Rectangle {
                required property int index
                height:bar.line;width:bar.segments?(bar.width-10*parent.spacing)/11:bar.width
                radius:height/2;color:"#50626a"
                Rectangle { height:parent.height;radius:height/2;width:parent.width*(bar.segments?Math.max(0,Math.min(1,bar.shown*11-index)):bar.shown);color:bar.accent }
            }
        }
    }
    Rectangle {
        visible:!bar.segments && !bar.passive && !bar.reason
        width:bar.line*2.15;height:width;radius:width/2;x:(parent.width-width)*bar.shown
        anchors.verticalCenter:parent.verticalCenter;color:bar.accent;border.color:"white";border.width:Math.max(1,width*.09)
        Rectangle { anchors.fill:parent;anchors.margins:-parent.width*.26;radius:width/2;color:Qt.alpha(bar.accent,.18) }
    }
    MouseArea {
        id:mouse;anchors.fill:parent;hoverEnabled:true;enabled:!bar.passive
        cursorShape:bar.reason?Qt.ForbiddenCursor:Qt.PointingHandCursor
        property string origin:""
        onPressed:{origin=bar.bindingKey;bar.forceActiveFocus()}
        onReleased:if(!bar.reason && origin===bar.bindingKey)bar.setValue(Math.min(1,Math.max(0,mouseX/width)))
        onWheel:event=>bar.adjust(event.angleDelta.y>0?1:-1)
    }
    ToolTip.visible:!!reason && (mouse.containsMouse || activeFocus)
    ToolTip.text:reason
}
