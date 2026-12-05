import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id:hud
    objectName:"flightHudWindow"
    title:Theme.profile.toUpperCase()+" · HUD"
    flags:Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    transientParent:null
    color:"transparent"
    visible:false
    property real availableWidth:460
    property real availableHeight:400
    property real contentScale:1
    property bool compact:false
    property real exposure:1
    property real factPulse:0
    readonly property string factKey:(record.semantic_key || record.id || "")+"/"+(instrument.value || "")+"/"+(instrument.tone || "")
    onFactKeyChanged:if(visible && panel.preferences.animations) pulse.restart()
    onVisibleChanged: {
        if(visible && panel.preferences.animations) opening.restart();
        else { opening.stop();pulse.stop();exposure=1;factPulse=0; }
    }
    NumberAnimation { id:opening;target:hud;property:"exposure";from:0;to:1;duration:180;easing.type:Easing.OutCubic }
    NumberAnimation { id:pulse;target:hud;property:"factPulse";from:.9;to:0;duration:300;easing.type:Easing.OutCubic }
    readonly property var flight:panel.flightView || ({})
    readonly property var record:flight.primary || ({})
    readonly property var instrument:record.instrument || ({})
    readonly property bool route:instrument.kind==="route"
    readonly property bool showInstrument:!!flight.primary && !compact
    width:Math.min(availableWidth,(showInstrument?440:indicator.implicitWidth)*contentScale)
    readonly property real requiredHeight:(content.implicitHeight+6+indicator.implicitHeight)*contentScale
    readonly property real minimumHeight:indicator.implicitHeight*contentScale
    height:Math.min(availableHeight,showInstrument?requiredHeight:minimumHeight)
    Item {
        id:content;width:Math.min(hud.availableWidth/hud.contentScale,440)
        visible:hud.showInstrument
        implicitHeight:body.implicitHeight+32
        height:implicitHeight;scale:hud.contentScale;transformOrigin:Item.TopLeft
        FlightFrame { anchors.fill:parent;cut:15;prominent:true;ink:FlightTheme.tone(hud.instrument.tone) }
        Rectangle { x:20;y:2;width:Math.max(0,parent.width-40);height:2;color:FlightTheme.bright;opacity:hud.factPulse }
        ColumnLayout {
            opacity:.75+.25*hud.exposure
            transform:Translate { x:Theme.warm?(1-hud.exposure)*10:0;y:Theme.warm?0:(1-hud.exposure)*5 }
            id:body;x:18;y:16;width:parent.width-36;spacing:9
            RowLayout {
                Layout.fillWidth:true;spacing:8
                Glyph { symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:25;Layout.preferredHeight:25 }
                Txt { text:Theme.profile.toUpperCase();size:17;strong:true;color:FlightTheme.paper;font.letterSpacing:1.4 }
                Rectangle { height:18;width:1;color:FlightTheme.edge;Layout.leftMargin:4;Layout.rightMargin:4 }
                Txt { text:hud.record.category_name || "НАВИГАЦИЯ";size:11;font.letterSpacing:1;color:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
            }
            Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
            RowLayout {
                Layout.fillWidth:true;spacing:10
                ColumnLayout {
                    Layout.fillWidth:true;spacing:0
                    Txt { text:hud.instrument.caption || hud.record.title || "";size:11;font.letterSpacing:1;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                    RowLayout {
                        Layout.fillWidth:true;spacing:6
                        Txt { objectName:"flightHudHero";text:hud.instrument.value || "—";size:text.length>7?34:64;font.family:FlightTheme.digits;strong:true;color:FlightTheme.tone(hud.instrument.tone);Layout.alignment:Qt.AlignBaseline;Layout.fillWidth:true;Layout.minimumWidth:0;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:22;maximumLineCount:1 }
                        Txt { text:hud.instrument.unit || "";size:14;color:FlightTheme.bright;Layout.alignment:Qt.AlignBaseline;Layout.fillWidth:true }
                    }
                }
                Loader {
                    Layout.preferredWidth:Math.min(150,body.width*.41);Layout.preferredHeight:105
                    sourceComponent:hud.route?routeMap:otherDial
                }
            }
            RowLayout {
                Layout.fillWidth:true;spacing:7
                Glyph { symbol:hud.route?"flag":hud.instrument.glyph || "info";color:FlightTheme.ink;Layout.preferredWidth:17;Layout.preferredHeight:17 }
                Txt { text:hud.instrument.destination || hud.record.title || "";size:20;strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
            }
            Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge;opacity:.7 }
            RowLayout {
                Layout.fillWidth:true;spacing:7
                Glyph { symbol:hud.instrument.tone==="success"?"check":"caret-right";color:FlightTheme.tone(hud.instrument.tone);Layout.preferredWidth:15;Layout.preferredHeight:15 }
                Txt { text:hud.route ? ((hud.flight.route || {}).next_system ? "Далее · "+hud.flight.route.next_system : hud.instrument.state || "") : hud.instrument.state || hud.record.detail || ""
                    size:13;color:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
            }
            Txt { visible:hud.route && (hud.flight.route || {}).map_mode==="schematic";text:"Схема · координаты маршрута недоступны";size:11;color:FlightTheme.muted;Layout.fillWidth:true }
        }
        Component { id:routeMap;FlightRoute { nodes:hud.instrument.nodes || [];compact:true;mode:(hud.flight.route || {}).map_mode || "schematic";current:hud.flight.status==="current" } }
        Component { id:otherDial;GameplayDial { instrument:hud.instrument;ink:FlightTheme.tone(hud.instrument.tone);current:hud.record.current } }
    }
    FlightIndicator {
        id:indicator
        width:Math.min(hud.width/hud.contentScale,implicitWidth);height:implicitHeight
        x:hud.width-width*hud.contentScale
        y:hud.showInstrument?(content.implicitHeight+6)*hud.contentScale:0
        scale:hud.contentScale;transformOrigin:Item.TopLeft
        opacity:.75+.25*hud.exposure
    }
}
