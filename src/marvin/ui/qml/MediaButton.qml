import QtQuick
import QtQuick.Controls.Basic
import "."

Button {
    id: b
    property color accent: Theme.warm ? "#ffb65c" : "#93e0ff"
    property string symbol: ""
    property string reason: ""
    property string hint: ""
    property real px: 22
    property real iconSize: px*1.1
    property bool flatInk: false
    property bool outlined: !flatInk
    property bool chosen: false
    property bool circle: false
    property bool motion: panel.preferences.mediaMotion && panel.preferences.animations
    property color ink: chosen ? "#081822" : Theme.warm ? "#fff0dc" : "#f7fbff"
    implicitHeight: 52
    implicitWidth: row.implicitWidth+32
    hoverEnabled: true
    scale: down ? .95 : 1
    Accessible.name: (hint || text) + (reason ? ". " + reason : "")
    Accessible.description: reason
    ToolTip.visible: (hovered || visualFocus || down) && !!(reason || hint)
    ToolTip.text: reason || hint
    ToolTip.delay: 180
    Behavior on scale { NumberAnimation { duration:b.motion ? 95 : 0 } }
    background: Rectangle {
        radius: b.circle ? height/2 : Math.min(height*.45,22)
        border.width: b.visualFocus ? 3 : b.outlined ? (b.circle?2.5:1) : 0
        border.color: b.visualFocus ? "white" : Qt.alpha(b.accent,b.circle||b.hovered||b.chosen?1:.55)
        gradient: Gradient {
            GradientStop { position:0; color:b.chosen?Qt.lighter(b.accent,1.24):Qt.alpha(b.accent,b.down?.38:b.hovered?.23:b.circle?.20:b.flatInk?0:.08) }
            GradientStop { position:1; color:b.chosen?b.accent:Qt.alpha(b.accent,b.down?.24:b.hovered?.11:b.circle?.04:b.flatInk?0:.02) }
        }
        Repeater {
            model:b.circle ? 7 : 0
            Rectangle {
                required property int index
                anchors.centerIn:parent
                width:parent.width+index*3;height:width;radius:width/2
                color:"transparent";border.width:3;border.color:Qt.alpha(b.accent,.11-index*.014)
            }
        }
    }
    contentItem: Item {
        opacity:b.reason?.55:1
        Row {
            id:row
            anchors.centerIn:parent
            spacing: b.text && b.symbol ? b.px*.55 : 0
            Glyph { anchors.verticalCenter:parent.verticalCenter;visible:!!b.symbol;symbol:b.symbol;width:b.iconSize;height:width;color:b.ink }
            MediaText { anchors.verticalCenter:parent.verticalCenter;visible:!!b.text;text:b.text;px:b.px;color:b.ink;strong:b.chosen }
        }
        Rectangle {
            visible:!!b.reason; anchors.centerIn:parent;width:b.iconSize*1.28;height:2
            color:b.ink;rotation:-46
        }
    }
}
