import QtQuick
import QtQuick.Layouts

Item {
    id:dial
    property var route:({})
    readonly property bool known:typeof route.jump_index==="number" && route.total_jumps>0
    readonly property color ink:route.status==="arrived"?FlightTheme.good:FlightTheme.ink
    property real fraction:known?Math.min(1,route.jump_index/route.total_jumps):0
    Behavior on fraction { enabled:dial.known && panel.preferences.animations && dial.Window.window.visible;NumberAnimation { duration:550;easing.type:Easing.OutCubic } }
    onFractionChanged:face.requestPaint()
    onInkChanged:face.requestPaint()
    onKnownChanged:face.requestPaint()
    Canvas {
        id:face
        anchors.centerIn:parent
        width:Math.max(1,Math.min(parent.width,parent.height*1.08,240));height:width
        onPaint:{
            const c=getContext("2d"),r=width/2
            c.reset();c.translate(r,r);c.scale(r/100,r/100)
            function arc(radius,part,color,weight) {
                c.beginPath();c.arc(0,0,radius,.75*Math.PI,(.75+1.5*part)*Math.PI)
                c.lineWidth=weight;c.strokeStyle=color;c.stroke()
            }
            c.fillStyle=FlightTheme.well.toString();c.beginPath();c.arc(0,0,81,0,2*Math.PI);c.fill()
            c.globalAlpha=.6
            arc(82,1,FlightTheme.edge.toString(),15)
            c.globalAlpha=1
            if(dial.known && dial.fraction>0)arc(82,dial.fraction,dial.ink.toString(),15)
            c.rotate(-.75*Math.PI)
            for(let i=0;i<=45;i++){
                c.beginPath();c.moveTo(0,-95);c.lineTo(0,i%5===0?-84:-91)
                c.lineWidth=i%5===0?1.8:1;c.strokeStyle=dial.ink.toString();c.stroke()
                c.rotate(Math.PI/30)
            }
        }
        Column {
            anchors.centerIn:parent;width:parent.width*.71
            Glyph { anchors.horizontalCenter:parent.horizontalCenter;symbol:dial.route.status==="arrived"?"check-circle":"rocket";width:parent.width*.21;height:width;color:dial.ink }
            Txt { width:parent.width;horizontalAlignment:Text.AlignHCenter;size:Math.min(42,face.width*.24);strong:true;font.family:FlightTheme.digits;color:FlightTheme.paper
                text:FlightTheme.number(dial.route.remaining_jumps);fontSizeMode:Text.HorizontalFit;minimumPixelSize:16;wrapMode:Text.NoWrap }
            Txt { width:parent.width;horizontalAlignment:Text.AlignHCenter;size:13;color:FlightTheme.bright;text:qsTranslate("FlightProgress", "REMAINING") }
        }
    }
}
