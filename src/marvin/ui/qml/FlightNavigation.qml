import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: nav
    property var flight: ({})
    property var ui: ({})
    readonly property var route: flight.route || ({})
    readonly property var nodes: route.nodes || []
    readonly property bool narrow: width < 1020
    property bool details:false
    readonly property bool small: width < 700
    readonly property string selection: ui.selected_node || (nodes.find(n=>n.current) || nodes[0] || {}).key || ""
    readonly property var selected: nodes.find(n=>n.key===selection) || ({})
    onUiChanged:if(!steps.moving) steps.contentY=Math.max(0,Math.min(Number(ui.route_scroll)||0,steps.contentHeight-steps.height))
    readonly property bool usable: route.status === "plotted" || route.status === "en_route" || route.status === "arrived" || route.status === "clear_pending"
    readonly property var nextNode:nodes.find(n=>n.next) || ({})
    readonly property bool arrived:route.status==="arrived"
    component Metric:ColumnLayout {
        property string label
        property string value
        Layout.fillWidth:true;spacing:2
        Txt { Layout.fillWidth:true;text:parent.label;size:13;color:FlightTheme.muted;maximumLineCount:2;elide:Text.ElideRight }
        Txt { Layout.fillWidth:true;text:parent.value;size:19;strong:true;font.family:FlightTheme.digits;color:FlightTheme.bright;maximumLineCount:1;elide:Text.ElideRight }
    }
    Flickable {
        id:viewport;objectName:"flightNavigationViewport"
        anchors.fill:parent;clip:true
        contentWidth:width
        contentHeight:Math.max(height,layout.implicitHeight,nav.narrow?580:510)
        boundsBehavior:Flickable.StopAtBounds
        ScrollBar.vertical:MarvinScrollBar {}
    GridLayout {
        id:layout
        width:viewport.width;height:viewport.contentHeight
        columns: nav.narrow ? 1 : 3
        columnSpacing:12; rowSpacing:12
        RowLayout {
            visible:nav.narrow; Layout.column:0;Layout.row:0;Layout.fillWidth:true
            spacing:12
            Txt {
                text:nav.route.destination || (nav.flight.route?"Цель неизвестна":"Маршрут не задан")
                Layout.fillWidth:true;size:20;strong:true;color:FlightTheme.paper
                maximumLineCount:1;elide:Text.ElideRight
            }
            Txt {
                text:"Осталось  "+FlightTheme.number(nav.route.remaining_jumps)+" / "+FlightTheme.number(nav.route.total_jumps)
                size:16;color:FlightTheme.bright
            }
            FlightButton {
                objectName:"flightDetailsToggle"
                text:nav.details?"Карта":"Этапы";glyph:nav.details?"crosshair":"list-checks"
                onClicked:{ nav.details=!nav.details;viewport.contentY=0 }
            }
        }
        ColumnLayout {
            visible:!nav.narrow || nav.details
            Layout.row:nav.narrow?2:0; Layout.column:0
            Layout.preferredWidth:nav.narrow?-1:Math.max(220,layout.width*.208)
            Layout.fillWidth:nav.narrow
            Layout.fillHeight:!nav.narrow
            spacing:10
            FlightFrame {
                Layout.fillWidth:true;Layout.preferredHeight:summary.implicitHeight+30
                ColumnLayout {
                    id:summary;anchors.fill:parent;anchors.margins:15;spacing:6
                    RowLayout {
                        Layout.fillWidth:true
                        Txt { text:"НАЗНАЧЕНИЕ";size:14;font.letterSpacing:1.3;color:FlightTheme.bright;Layout.fillWidth:true }
                        Glyph { symbol:"crosshair";color:FlightTheme.ink;Layout.preferredWidth:21;Layout.preferredHeight:21 }
                    }
                    Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                    Txt {
                        objectName:"flightDestination";text:nav.route.destination || (nav.flight.route?"Цель неизвестна":"Маршрут не задан")
                        Layout.fillWidth:true;size:nav.narrow?25:Math.min(43,summary.width*.14);strong:true;color:FlightTheme.paper
                        maximumLineCount:2;elide:Text.ElideRight
                    }
                    Txt { text:"ТЕКУЩАЯ · "+(nav.flight.system || "Неизвестна");size:15;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                    RowLayout {
                        Layout.fillWidth:true;spacing:9
                        Metric { label:"Пройдено";value:FlightTheme.number(nav.route.jump_index)+" / "+FlightTheme.number(nav.route.total_jumps) }
                        Rectangle { width:1;Layout.fillHeight:true;color:FlightTheme.edge }
                        Metric { label:"Осталось";value:FlightTheme.number(nav.route.remaining_route_ly," св. л.") }
                        Metric { visible:nav.narrow;label:"Прыжков осталось";value:FlightTheme.number(nav.route.remaining_jumps) }
                    }
                    FlightSegments { Layout.fillWidth:true;route:nav.route }
                }
            }
            FlightFrame {
                visible:!nav.narrow;Layout.fillWidth:true;Layout.fillHeight:true
                Layout.minimumHeight:270
                ColumnLayout {
                    anchors.fill:parent;anchors.margins:15;spacing:8
                    Txt { text:"ПРЫЖКИ";size:14;font.letterSpacing:1.3;color:FlightTheme.bright }
                    Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                    FlightProgress { Layout.fillWidth:true;Layout.fillHeight:true;route:nav.route }
                    Metric { label:"Пройдено";value:FlightTheme.number(nav.route.flown_ly," св. л.") }
                    Metric { label:"Длина плана";value:FlightTheme.number(nav.route.route_length_ly," св. л.") }
                }
            }
        }
        GridLayout {
            visible:!nav.narrow || !nav.details
            Layout.row:nav.narrow?1:0; Layout.column:nav.narrow?0:1
            columns:1
            Layout.fillWidth:true; Layout.fillHeight:true
            Layout.minimumWidth:nav.narrow?260:300
            rowSpacing:nav.narrow?7:12
            FlightFrame {
                Layout.row:0;Layout.column:0
                Layout.fillWidth:true; Layout.fillHeight:true
                Layout.minimumHeight:nav.narrow?270:258
                fill:FlightTheme.well; cut:11
                ColumnLayout {
                    anchors.fill:parent; anchors.margins:8; spacing:0
                    RowLayout {
                        Layout.fillWidth:true; Layout.margins:8; spacing:8
                        Txt { text:nav.route.map_mode!=="spatial" ? "СХЕМА МАРШРУТА" : "ПРОСТРАНСТВЕННАЯ КАРТА"; size:14; font.letterSpacing:1; color:FlightTheme.bright; Layout.fillWidth:true; elide:Text.ElideRight; maximumLineCount:1 }
                        Txt { text:nav.route.map_mode!=="spatial" ? "БЕЗ XYZ" : "ПРОЕКЦИЯ XYZ"; size:12; color:FlightTheme.muted; visible:!nav.small }
                    }
                    Rectangle { Layout.fillWidth:true; height:1; color:FlightTheme.edge }
                    Item {
                        Layout.fillWidth:true; Layout.fillHeight:true
                        FlightRoute {
                            id:chart; objectName:"flightRouteMap"; anchors.fill:parent
                            nodes:nav.nodes; mode:nav.route.map_mode || "schematic"; selectedKey:nav.selection
                            zoom:nav.ui.zoom || 1; interactive:true
                            current:nav.flight.status==="current" && nav.usable
                            onNodeSelected:key=>panel.selectFlightNode(key)
                            onZoomRequested:value=>panel.setFlightZoom(value)
                        }
                        Column {
                            x:8;y:8;spacing:4
                            FlightButton { objectName:"flightZoomIn"; width:34; height:32; text:"+"; hint:"Приблизить карту"; enabled:(nav.ui.zoom||1)<3; onClicked:panel.setFlightZoom(Math.min(3,(nav.ui.zoom||1)+.25)) }
                            FlightButton { objectName:"flightZoomOut"; width:34; height:32; text:"−"; hint:"Отдалить карту"; enabled:(nav.ui.zoom||1)>.75; onClicked:panel.setFlightZoom(Math.max(.75,(nav.ui.zoom||1)-.25)) }
                            FlightButton { objectName:"flightZoomReset"; width:34; height:32; glyph:"crosshair"; hint:"Показать весь маршрут"; onClicked:panel.setFlightZoom(1) }
                        }
                        Column {
                            visible:nav.nodes.length===0
                            anchors.centerIn:parent; width:Math.min(parent.width-90,370); spacing:12
                            Glyph { anchors.horizontalCenter:parent.horizontalCenter; width:40;height:40;symbol:"edgpt-emblem";color:FlightTheme.ink }
                            Txt { width:parent.width;text:nav.route.reason_text || nav.flight.reason_text || "Проложите маршрут в карте галактики";size:19;strong:true;color:FlightTheme.paper;horizontalAlignment:Text.AlignHCenter }
                            Txt { width:parent.width;text:"Command покажет подтверждённый путь после получения данных игры.";size:14;color:FlightTheme.muted;horizontalAlignment:Text.AlignHCenter }
                        }
                    }
                    Rectangle { Layout.fillWidth:true; height:1; color:FlightTheme.edge }
                    RowLayout {
                        Layout.fillWidth:true; Layout.margins:10;spacing:16
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:3
                            Txt { text:"ВЫБРАНА СИСТЕМА";size:12;font.letterSpacing:1;color:FlightTheme.muted }
                            Txt { objectName:"flightSelectedNode";text:nav.selected.name || "—";size:17;strong:true;color:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                        }
                        ColumnLayout {
                            visible:!!nav.selected.star_class;spacing:3
                            Txt { text:"КЛАСС";size:12;font.letterSpacing:1;color:FlightTheme.muted }
                            Txt { text:nav.selected.star_class || "—";size:17;strong:true;color:FlightTheme.paper }
                        }
                        ColumnLayout {
                            visible:!nav.small;spacing:3
                            Txt { text:"УЧАСТОК";size:12;font.letterSpacing:.5;color:FlightTheme.muted }
                            Txt { text:FlightTheme.number(nav.selected.leg_ly," св. л.");size:17;strong:true;color:FlightTheme.paper }
                        }
                    }
                }
            }
            FlightLegs {
                Layout.column:0; Layout.row:nav.narrow?2:1
                visible:nav.nodes.length>1
                Layout.fillWidth:true;Layout.preferredHeight:Math.max(124,Math.min(168,layout.height*.22))
                nodes:nav.nodes;selection:nav.selection
            }
            FlightFrame {
                Layout.fillWidth:true;Layout.preferredHeight:Math.max(60,detail.implicitHeight+16)
                Layout.column:0; Layout.row:nav.narrow?1:2
                arrow:true;ink:nav.arrived?FlightTheme.good:FlightTheme.ink
                RowLayout {
                    anchors.centerIn:parent;width:Math.min(implicitWidth,parent.width*.86);spacing:10
                    Row {
                        spacing:-12
                        Repeater {
                            model:nav.arrived?1:3
                            Glyph { symbol:nav.arrived?"check-circle":"caret-right";color:nav.arrived?FlightTheme.good:FlightTheme.ink;width:30;height:30 }
                        }
                    }
                    ColumnLayout {
                        id:detail;Layout.fillWidth:true;spacing:1
                        Txt { text:nav.arrived?"МАРШРУТ ЗАВЕРШЁН":"СЛЕДУЮЩИЙ ПРЫЖОК";size:12;font.letterSpacing:1;color:FlightTheme.bright }
                        Txt {
                            text:nav.arrived?(nav.route.destination || "Прибытие подтверждено"):(nav.route.next_system || "Не определён")+
                                 (typeof nav.nextNode.leg_ly==="number"?"  ·  "+FlightTheme.number(nav.nextNode.leg_ly," св. л."):"")
                            size:20;strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight
                        }
                    }
                }
            }
            RowLayout {
                Layout.row:3;Layout.column:0
                visible:nav.narrow;Layout.fillWidth:true
                Metric { label:"Пройдено";value:FlightTheme.number(nav.route.flown_ly," св. л.") }
                Metric { label:"Длина плана";value:FlightTheme.number(nav.route.route_length_ly," св. л.") }
            }
        }
        FlightFrame {
            visible:!nav.narrow || nav.details
            Layout.column:nav.narrow?0:2; Layout.row:nav.narrow?1:0
            Layout.preferredWidth:nav.narrow?-1:Math.max(222,layout.width*.23)
            Layout.fillWidth:nav.narrow
            Layout.fillHeight:true
            Layout.minimumHeight:nav.narrow?360:280
            cut:11
            ColumnLayout {
                anchors.fill:parent;anchors.margins:12;spacing:8
                RowLayout {
                    Layout.fillWidth:true
                    Txt { text:"ЭТАПЫ МАРШРУТА";size:14;font.letterSpacing:1;color:FlightTheme.bright;Layout.fillWidth:true }
                    Glyph { symbol:"list-checks";color:FlightTheme.ink;Layout.preferredWidth:17;Layout.preferredHeight:17 }
                }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                ListView {
                    id:steps;objectName:"flightRouteSteps"
                    Layout.fillWidth:true;Layout.fillHeight:true
                    clip:true;spacing:2;model:nav.nodes
                    boundsBehavior:Flickable.StopAtBounds
                    reuseItems:true
                    Component.onCompleted:contentY=Math.max(0,Math.min(Number(nav.ui.route_scroll)||0,contentHeight-height))
                    onMovementEnded:panel.setFlightRouteScroll(Math.max(0,contentY))
                    ScrollBar.vertical:MarvinScrollBar {}
                    delegate:ItemDelegate {
                        id:step
                        required property var modelData
                        width:steps.width;implicitHeight:Math.max(64,contentItem.implicitHeight+12)
                        hoverEnabled:true
                        Accessible.name:(modelData.name || "Система")+". "+FlightTheme.nodeState(modelData)
                        onClicked:panel.selectFlightNode(modelData.key)
                        background:Rectangle {
                            color:step.modelData.key===nav.selection ? Qt.tint(FlightTheme.surface,Qt.rgba(FlightTheme.ink.r,FlightTheme.ink.g,FlightTheme.ink.b,.16)) : step.hovered?Qt.tint(FlightTheme.surface,Qt.rgba(FlightTheme.ink.r,FlightTheme.ink.g,FlightTheme.ink.b,.08)):"transparent"
                            Rectangle { anchors.bottom:parent.bottom;width:parent.width;height:1;color:step.modelData.key===nav.selection?FlightTheme.ink:FlightTheme.edge;opacity:step.modelData.key===nav.selection?1:.4 }
                            border.width:step.visualFocus?1:0;border.color:FlightTheme.bright
                        }
                        contentItem:RowLayout {
                            spacing:9
                            Glyph { symbol:step.modelData.current?"rocket":step.modelData.final?"flag":step.modelData.state==="visited"?"check-circle":"circle";color:step.modelData.current?FlightTheme.bright:FlightTheme.ink;Layout.preferredWidth:20;Layout.preferredHeight:20 }
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:3
                                Txt { text:step.modelData.name || "Неизвестная система";size:16;strong:step.modelData.current;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                                Txt { text:FlightTheme.nodeState(step.modelData);size:14;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                            }
                            Txt { text:step.modelData.index===0?"СТАРТ":FlightTheme.number(step.modelData.leg_ly," св. л.");size:14;color:FlightTheme.bright }
                        }
                    }
                }
                Txt { visible:nav.route.node_count>nav.nodes.length;text:"Показано "+nav.nodes.length+" из "+(nav.route.node_count||0)+" узлов; пропуски отмечены пунктиром.";size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                ColumnLayout {
                    spacing:3;Layout.fillWidth:true
                    Txt { text:"ПО ПРЯМОЙ ДО ЦЕЛИ";size:12;font.letterSpacing:.7;color:FlightTheme.muted }
                    Txt { text:FlightTheme.number(nav.route.direct_to_destination_ly," св. л.");size:19;strong:true;color:FlightTheme.bright }
                }
                FlightFrame {
                    Layout.fillWidth:true;Layout.preferredHeight:info.implicitHeight+22
                    ColumnLayout {
                        id:info;anchors.fill:parent;anchors.margins:11;spacing:4
                        Txt { text:nav.route.reason_text || (nav.selected.key?FlightTheme.nodeState(nav.selected):"Нет выбранной системы");size:14;color:FlightTheme.bright;Layout.fillWidth:true }
                        Txt { visible:!!nav.selected.key;text:nav.selected.name || "—";size:18;strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                        Txt { visible:!!nav.selected.key;text:"Класс "+(nav.selected.star_class || "неизвестен")+"  ·  "+(nav.selected.index===0?"Начало пути":"Участок "+FlightTheme.number(nav.selected.leg_ly," св. л."));size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    }
                }
            }
        }
    }
    }
}
