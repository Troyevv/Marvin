import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id:overlay
    objectName:"terminalHudWindow"
    title:Theme.profile.toUpperCase()+" · HUD экзобиологии"
    flags:Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    color:"transparent";visible:false;transientParent:null
    property real limitScale:10
    property real availableWidth:392
    readonly property var preferences:exo.hudSettings
    readonly property real hudZoom:Math.min(preferences.scale/100, limitScale)
    width:Math.ceil(availableWidth*hudZoom)
    height:Math.ceil((structure.implicitHeight+21)*hudZoom)
    readonly property var live:exo.telemetry
    readonly property bool compact:availableWidth<350
    readonly property bool fresh:live.quality==="fresh" || live.quality==="held"
    readonly property bool ready:fresh && !!live.ready
    readonly property bool late:live.quality==="stale" || live.quality==="missing" || live.quality==="invalid"
    readonly property color state:ready?FlightTheme.good:late?FlightTheme.caution:FlightTheme.ink
    readonly property string numeric:fresh || live.quality==="unknown_threshold"?FlightTheme.number(live.nearest):"—"
    readonly property string threshold:typeof live.threshold==="number"?"/ "+FlightTheme.number(live.threshold," м"):"м"
    readonly property string cue:live.quality==="analysis"?"ОЖИДАЕТСЯ АНАЛИЗ":ready?"РАЗНЕСЕНИЕ ДОСТАТОЧНО":live.quality==="stale"?"КООРДИНАТЫ УСТАРЕЛИ":live.quality==="unknown_threshold"?"ПОРОГ НЕИЗВЕСТЕН":late?"ОЖИДАЮТСЯ КООРДИНАТЫ":fresh&&!live.threshold?"ПОРОГ НЕИЗВЕСТЕН":"НУЖНО ОТОЙТИ"
    readonly property string rest:fresh && typeof live.remaining==="number"?FlightTheme.number(live.remaining," м"):"—"
    readonly property string subtitle:late?(live.last?"Последнее · "+FlightTheme.number(live.last.value," м")+" · "+live.last.utc.slice(11,19)+" UTC":"Нет свежего положения"):live.quality==="held"?"Фиксация · "+live.source_time.slice(11,19)+" UTC":ready?"Сверьте игровой анализатор":live.quality==="analysis"?"Третья проба принята":"Порог "+(live.threshold?FlightTheme.number(live.threshold," м"):"неизвестен")
    property real reveal:1
    onVisibleChanged:{
        if(visible) arc.requestPaint()
        if(visible && panel.preferences.animations) opening.restart()
        else {opening.stop();reveal=1}
    }
    NumberAnimation {id:opening;target:overlay;property:"reveal";from:0;to:1;duration:Theme.warm?230:180;easing.type:Easing.OutCubic}

    component Label:TerminalText {size:overlay.compact?10:11;color:FlightTheme.bright;font.letterSpacing:.45;maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:9;Layout.minimumWidth:0}
    component Digit:TerminalText {size:overlay.compact?31:42;strong:true;color:overlay.state;font.family:FlightTheme.digits;maximumLineCount:1;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:14;Layout.minimumWidth:0}

    Item {
        id:logical
        width:overlay.availableWidth;height:overlay.height/overlay.hudZoom
        scale:overlay.hudZoom;transformOrigin:Item.TopLeft;opacity:overlay.reveal
        FlightFrame {
            anchors.fill:parent;cut:12;fill:FlightTheme.well;prominent:true;ink:overlay.state
            opacity:overlay.preferences.opacity/100
        }
        ColumnLayout {
            id:structure
            x:11;y:10;width:parent.width-22;spacing:5
            RowLayout {
                Layout.fillWidth:true;spacing:5
                Glyph {symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:21;Layout.preferredHeight:21}
                Label {text:Theme.profile.toUpperCase();color:FlightTheme.paper;size:12;strong:true}
                Rectangle {width:1;height:12;color:FlightTheme.edge}
                Label {text:"ЭКЗОБИОЛОГИЯ";Layout.fillWidth:true}
                Label {text:panel.flightHotkeyActive || "";color:FlightTheme.muted;size:10}
            }
            Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge;opacity:.82}
            Label {objectName:"terminalHudSpecies";text:exo.hudTaxon;size:overlay.compact?16:19;color:FlightTheme.paper;strong:true;Layout.fillWidth:true}
            RowLayout {
                Layout.fillWidth:true;spacing:7
                Item {
                    Layout.preferredWidth:overlay.compact?114:145;Layout.preferredHeight:overlay.compact?105:117
                    Canvas {
                        id:arc;objectName:"terminalFieldArc";anchors.fill:parent
                        property color ink:overlay.state
                        property real ratio:overlay.fresh ? (overlay.live.fraction||0) : 0
                        Behavior on ratio {enabled:overlay.fresh && overlay.visible && panel.preferences.animations;NumberAnimation {duration:150;easing.type:Easing.Linear}}
                        Behavior on ink {enabled:overlay.visible && panel.preferences.animations;ColorAnimation {duration:140}}
                        onRatioChanged:if(overlay.visible)requestPaint()
                        onInkChanged:if(overlay.visible)requestPaint()
                        onVisibleChanged:if(visible)requestPaint()
                        onPaint:{
                            const c=getContext("2d"),r=height*.408,a=.72*Math.PI,b=1.56*Math.PI
                            c.reset();c.translate(width/2,height/2)
                            c.lineWidth=4;c.strokeStyle=FlightTheme.edge.toString();c.beginPath();c.arc(0,0,r,a,a+b);c.stroke()
                            if(ratio>0){c.strokeStyle=ink.toString();c.beginPath();c.arc(0,0,r,a,a+b*ratio);c.stroke()}
                            c.globalAlpha=.69;c.lineWidth=1;c.strokeStyle=ink.toString();c.rotate(a);c.beginPath()
                            for(let i=0;i<32;i++){c.moveTo(r*1.103,0);c.lineTo(r*(i%4===0?1.19:1.145),0);c.rotate(b/32)}
                            c.stroke()
                        }
                    }
                    ColumnLayout {
                        anchors.centerIn:parent;width:parent.width*.71;spacing:0
                        Label {text:"ОТ ПРОБЫ";size:9;Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter}
                        Digit {objectName:"terminalHudMeasure";text:overlay.numeric;horizontalAlignment:Text.AlignHCenter;Layout.fillWidth:true}
                        Label {text:overlay.threshold;horizontalAlignment:Text.AlignHCenter;Layout.fillWidth:true}
                    }
                }
                ColumnLayout {
                    Layout.fillWidth:true;spacing:3
                    Label {objectName:"terminalHudCue";text:overlay.cue;strong:true;color:overlay.state;Layout.fillWidth:true;size:overlay.compact?10:12}
                    Digit {objectName:"terminalHudRemaining";visible:overlay.fresh && !!overlay.live.threshold;text:overlay.rest;size:overlay.compact?28:34;Layout.fillWidth:true;color:overlay.ready?overlay.state:FlightTheme.paper}
                    Label {visible:overlay.ready||overlay.late||!overlay.fresh||!overlay.live.threshold;text:overlay.subtitle;Layout.fillWidth:true;color:FlightTheme.muted}
                    RowLayout {
                        Layout.fillWidth:true;spacing:5
                        Label {text:"ПРОБЫ";size:10}
                        Repeater {
                            model:3
                            Rectangle {
                                required property int index
                                readonly property bool hit:index<(overlay.live.count||0)
                                width:10;height:10;radius:width/2;color:hit?FlightTheme.good:FlightTheme.well
                                border.color:hit?FlightTheme.good:FlightTheme.edge
                            }
                        }
                        Item {Layout.fillWidth:true}
                        Label {objectName:"terminalHudCount";text:(overlay.live.count||0)+" / 3";strong:true;color:FlightTheme.paper;size:13}
                    }
                    Label {text:overlay.live.transport || "";Layout.fillWidth:true;color:FlightTheme.muted;size:9}
                }
            }
        }
    }
}
