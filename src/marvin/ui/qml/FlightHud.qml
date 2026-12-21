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
    property real availableWidth:552
    property real availableHeight:400
    property real contentScale:1
    property real exposure:1
    property real factPulse:0
    property bool retiring:false
    // Keep the last complete frame only for the short exit transition.
    readonly property var live:panel.flightView || ({})
    property var flight:({})
    onLiveChanged:if(live.primary) flight=live
    Component.onCompleted:flight=live
    readonly property var record:flight.primary || ({})
    readonly property var instrument:record.instrument || ({})
    readonly property var plan:flight.route || ({})
    readonly property bool assistant:record.category==="assistant"
    readonly property bool route:instrument.kind==="route"
    readonly property bool arrived:route && plan.status==="arrived"
    readonly property color accent:assistant && record.attention ? FlightTheme.caution : arrived ? FlightTheme.good : FlightTheme.tone(instrument.tone)
    readonly property string recordKey:record.semantic_key || record.id || ""
    readonly property bool critical:record.level===0 || record.level==="P0"
    readonly property var readings:(instrument.readings || []).slice(0,2)
    readonly property bool gauge:instrument.kind==="fuel" || instrument.kind==="hull"
    readonly property string factKey:recordKey+"/"+(record.plan_expiry || instrument.value || "")+"/"+(instrument.tone || "")
    onFactKeyChanged:if(visible && panel.preferences.animations && !retiring) pulse.restart()
    onCriticalChanged:if(critical) { opening.stop();closing.stop();exposure=1 }
    onVisibleChanged: {
        if(visible && !critical && panel.preferences.animations) opening.restart()
        else { opening.stop();closing.stop();pulse.stop();exposure=1;factPulse=0 }
    }
    onRetiringChanged: {
        if(retiring && visible) {
            opening.stop()
            if(panel.preferences.animations) closing.restart()
            else hide()
        } else if(closing.running) { closing.stop();if(!critical)opening.restart() }
    }
    NumberAnimation { id:opening;target:hud;property:"exposure";from:0;to:1;duration:Theme.warm?300:240;easing.type:Easing.OutCubic }
    NumberAnimation { id:closing;target:hud;property:"exposure";to:0;duration:220;easing.type:Easing.InCubic;onFinished:if(hud.retiring)hud.hide() }
    NumberAnimation { id:pulse;target:hud;property:"factPulse";from:.9;to:0;duration:350;easing.type:Easing.OutCubic }
    width:availableWidth
    readonly property real requiredHeight:Math.ceil((body.implicitHeight+30)*contentScale)
    height:Math.min(availableHeight,requiredHeight)
    Item {
        id:content;width:hud.width/hud.contentScale;height:hud.height/hud.contentScale
        scale:hud.contentScale;transformOrigin:Item.TopLeft
        opacity:hud.exposure
        transform:Translate { x:Theme.warm?(hud.exposure-1)*32:0;y:Theme.warm?0:(1-hud.exposure)*12 }
        FlightFrame { anchors.fill:parent;cut:15;prominent:true;ink:hud.accent;fill:FlightTheme.well }
        Rectangle { x:20;y:2;width:Math.max(0,parent.width-40);height:2;color:FlightTheme.bright;opacity:hud.factPulse }
        ColumnLayout {
            id:body;x:16;y:14;width:parent.width-32;spacing:7
            RowLayout {
                Layout.fillWidth:true;spacing:7
                Glyph { symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:24;Layout.preferredHeight:24 }
                Txt { text:Theme.profile.toUpperCase();size:17;strong:true;color:FlightTheme.paper;font.letterSpacing:1 }
                Rectangle { height:16;width:1;color:FlightTheme.ink }
                Txt { text:(hud.record.category_name || "Навигация").toUpperCase();size:13;font.letterSpacing:.7;color:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                Txt {
                    objectName:"flightHotkeyHint"
                    text:panel.flightHotkeyActive || "Сочетание недоступно"
                    size:13;strong:true;color:panel.flightHotkeyActive?FlightTheme.paper:FlightTheme.caution
                    Layout.maximumWidth:body.width*.36;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:11;elide:Text.ElideRight
                }
            }
            Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
            RowLayout {
                Layout.fillWidth:true;spacing:7
                Glyph { symbol:hud.route?"flag":hud.instrument.glyph || "info";color:hud.accent;Layout.preferredWidth:20;Layout.preferredHeight:20 }
                Txt { objectName:"flightHudTitle";text:hud.route ? (hud.plan.destination || "Цель неизвестна")+(hud.record.station_name?" · "+hud.record.station_name:"") : hud.record.title || "";size:!hud.route && body.width<380 && text.length>28?17:22;strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:hud.route?2:3;elide:Text.ElideRight }
                Txt {
                    visible:hud.route && hud.plan.map_mode==="spatial"
                    text:body.width>=380?"ПРОЕКЦИЯ XYZ":"XYZ"
                    size:12;color:FlightTheme.muted
                }
            }
            ColumnLayout {
                visible:hud.assistant;Layout.fillWidth:true;spacing:6
                Txt {
                    objectName:"planHudDestination";Layout.fillWidth:true
                    text:hud.record.destination || "";strong:true;size:17;color:hud.accent
                    maximumLineCount:2;elide:Text.ElideRight
                }
                Txt {
                    Layout.fillWidth:true;text:hud.record.detail || "";color:FlightTheme.bright
                    size:14;maximumLineCount:2;elide:Text.ElideRight
                }
                RowLayout {
                    Layout.fillWidth:true;spacing:4
                    Repeater {
                        model:hud.record.steps || []
                        Rectangle {
                            required property int index
                            required property bool modelData
                            Layout.fillWidth:true;height:4
                            color:modelData?FlightTheme.good:index+1===hud.record.stage?hud.accent:FlightTheme.edge
                        }
                    }
                }
                Txt {
                    objectName:"planHudProgress";Layout.fillWidth:true;size:14;color:FlightTheme.paper
                    text:hud.assistant ? (hud.record.attention?"Нужна сверка":"Сопровождение")+
                        "  ·  Этап "+hud.record.stage+"  ·  Готово "+hud.record.completed+" из "+hud.record.steps.length : ""
                }
            }
            RowLayout {
                visible:!hud.assistant
                Layout.fillWidth:true;spacing:3
                FlightFrame {
                    Layout.preferredWidth:hud.route ? Math.max(112,body.width*.32) : body.width*.57
                    Layout.preferredHeight:112;cut:13;ink:hud.accent;prominent:true
                    Column {
                        anchors.centerIn:parent;width:parent.width-16
                        Txt { text:hud.arrived?"ПРИБЫТИЕ":hud.instrument.caption || "";size:13;color:FlightTheme.bright;width:parent.width;horizontalAlignment:Text.AlignHCenter;maximumLineCount:1;elide:Text.ElideRight }
                        RowLayout {
                            width:parent.width;spacing:3
                            Txt { objectName:"flightHudHero";text:hud.instrument.value || hud.instrument.state || "—";size:hud.instrument.value?52:24;font.family:FlightTheme.digits;strong:true;color:hud.accent;horizontalAlignment:Text.AlignHCenter;Layout.fillWidth:true;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:13;maximumLineCount:1;elide:Text.ElideRight }
                            Txt { visible:hud.route && typeof hud.plan.total_jumps==="number" && typeof hud.plan.remaining_jumps==="number";text:"/ "+FlightTheme.number(hud.plan.total_jumps);size:19;Layout.maximumWidth:parent.width*.48;color:FlightTheme.bright;wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:11 }
                        }
                        Txt { width:parent.width;horizontalAlignment:Text.AlignHCenter;text:hud.instrument.unit || "";size:15;color:FlightTheme.paper;fontSizeMode:Text.HorizontalFit;minimumPixelSize:12;maximumLineCount:1;elide:Text.ElideRight }
                    }
                }
                Loader {
                    Layout.fillWidth:true;Layout.preferredHeight:114
                    sourceComponent:hud.route?routeMap:hud.readings.length && !hud.gauge?details:otherDial
                }
            }
            FlightSegments { Layout.fillWidth:true;Layout.leftMargin:3;route:hud.route?hud.plan:({}) }
            FlightFrame {
                visible:!hud.assistant;Layout.fillWidth:true;Layout.preferredHeight:Math.max(39,nextRow.implicitHeight+12)
                ink:hud.accent;cut:10
                RowLayout {
                    id:nextRow;anchors.centerIn:parent;width:parent.width-24;spacing:7
                    Glyph { symbol:hud.arrived || hud.instrument.tone==="success"?"check-circle":"caret-right";color:hud.accent;Layout.preferredWidth:20;Layout.preferredHeight:20 }
                    Txt { objectName:"flightHudStatus";text:hud.gauge && hud.readings.length ? hud.instrument.state+" · "+hud.readings[0].value : hud.arrived?(hud.record.station_name?"Вы в системе · выберите станцию в игре":"Маршрут завершён"):hud.route && hud.plan.next_system?"Далее · "+hud.plan.next_system:hud.instrument.state || hud.record.detail || ""
                        size:16;strong:true;color:hud.arrived?FlightTheme.good:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                }
            }
        }
        Component {
            id:routeMap
            Item {
                FlightRoute { anchors.fill:parent;anchors.bottomMargin:legend.visible?21:0;nodes:hud.instrument.nodes || [];compact:true;mode:hud.plan.map_mode || "schematic";current:hud.flight.status==="current" }
                Txt { id:legend;anchors.bottom:parent.bottom;width:parent.width;horizontalAlignment:Text.AlignHCenter;visible:hud.plan.map_mode!=="spatial";text:hud.instrument.nodes?.length?"Схема · без XYZ":"Нет координат";size:14;color:FlightTheme.muted }
            }
        }
        Component {
            id:details
            Item {
              Column {
                anchors.verticalCenter:parent.verticalCenter;width:parent.width
                leftPadding:12;spacing:5
                Repeater {
                    model:hud.readings
                    Column {
                        required property var modelData
                        required property int index
                        width:parent.width-parent.leftPadding
                        Txt {
                            text:modelData.label;size:13;color:FlightTheme.muted;width:parent.width
                            maximumLineCount:1;elide:Text.ElideRight
                            fontSizeMode:Text.HorizontalFit;minimumPixelSize:11;wrapMode:Text.NoWrap
                        }
                        Txt {
                            objectName:"flightHudReading"+index
                            text:modelData.value;size:width<145?15:16;strong:true;color:FlightTheme.paper;width:parent.width
                            maximumLineCount:hud.readings.length>1?2:3;elide:Text.ElideRight
                        }
                    }
                }
              }
            }
        }
        Component { id:otherDial;GameplayDial { instrument:hud.instrument;ink:hud.accent;current:hud.record.current } }
    }
}
