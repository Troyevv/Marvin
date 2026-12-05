import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: nav
    property var flight: ({})
    property var ui: ({})
    readonly property var route: flight.route || ({})
    readonly property var nodes: route.nodes || []
    readonly property bool narrow: width < 1050
    readonly property bool small: width < 760
    readonly property string selection: ui.selected_node || (nodes.find(n=>n.current) || nodes[0] || {}).key || ""
    readonly property var selected: nodes.find(n=>n.key===selection) || ({})
    onUiChanged:if(!steps.moving) steps.contentY=Math.max(0,Math.min(Number(ui.route_scroll)||0,steps.contentHeight-steps.height))
    readonly property bool usable: route.status === "en_route" || route.status === "arrived" || route.status === "clear_pending"
    function jumpText() {
        return FlightTheme.number(route.remaining_jumps, "");
    }
    Flickable {
        id:viewport;objectName:"flightNavigationViewport"
        anchors.fill:parent;clip:true
        contentWidth:width
        contentHeight:Math.max(height,layout.implicitHeight,nav.narrow?520:570)
        boundsBehavior:Flickable.StopAtBounds
        ScrollBar.vertical:MarvinScrollBar {}
    GridLayout {
        id:layout
        width:viewport.width;height:viewport.contentHeight
        columns: nav.narrow ? 2 : 3
        columnSpacing:12; rowSpacing:12
        ColumnLayout {
            Layout.preferredWidth: nav.narrow ? -1 : 248
            Layout.columnSpan: nav.narrow ? 2 : 1
            Layout.fillWidth:nav.narrow
            Layout.maximumWidth:nav.narrow?Infinity:248
            Layout.fillHeight:!nav.narrow
            spacing:12
            FlightFrame {
                Layout.fillWidth:true
                Layout.preferredHeight: nav.narrow ? summary.implicitHeight+28 : summary.implicitHeight+36
                cut:11
                ColumnLayout {
                    id:summary; anchors.fill:parent; anchors.margins:16; spacing:8
                    RowLayout {
                        Layout.fillWidth:true
                        Txt { text:"НАЗНАЧЕНИЕ"; size:11; font.letterSpacing:1.5; color:FlightTheme.bright }
                        Item { Layout.fillWidth:true }
                        Glyph { symbol:"flag"; color:FlightTheme.ink; Layout.preferredWidth:17; Layout.preferredHeight:17 }
                    }
                    Txt {
                        objectName:"flightDestination"
                        text:nav.route.destination || "Маршрут не задан"
                        Layout.fillWidth:true; size:nav.narrow?25:30; strong:true; color:FlightTheme.paper
                        maximumLineCount:2; elide:Text.ElideRight; Layout.maximumWidth:summary.width
                    }
                    Txt {
                        visible:!nav.narrow
                        text:"ТЕКУЩАЯ · "+(nav.flight.system || "Неизвестна")
                        size:12;color:FlightTheme.muted;Layout.fillWidth:true;Layout.maximumWidth:summary.width;maximumLineCount:2;elide:Text.ElideRight
                    }
                    RowLayout {
                        Layout.fillWidth:true; spacing:nav.narrow?24:12
                        ColumnLayout {
                            spacing:0
                            Txt { text:nav.jumpText(); size:nav.narrow?35:58; font.family:FlightTheme.digits; color:FlightTheme.bright; strong:true }
                            Txt { text:"ПРЫЖКОВ ОСТАЛОСЬ"; size:10; font.letterSpacing:1; color:FlightTheme.muted }
                        }
                        ColumnLayout {
                            visible:nav.narrow
                            Layout.fillWidth:true; spacing:3
                            Txt { text:"ТЕКУЩАЯ СИСТЕМА"; size:10; font.letterSpacing:.7; color:FlightTheme.muted }
                            Txt { text:nav.flight.system || "Неизвестна"; Layout.fillWidth:true; size:16; strong:true; color:FlightTheme.paper; maximumLineCount:2; elide:Text.ElideRight }
                        }
                    }
                    Item {
                        Layout.fillWidth:true; implicitHeight:5
                        Rectangle { anchors.fill:parent; color:FlightTheme.edge; opacity:.35 }
                        Rectangle {
                            height:parent.height
                            width:typeof nav.route.jump_index==="number" && nav.route.total_jumps>0 ? parent.width*Math.min(1,nav.route.jump_index/nav.route.total_jumps):0
                            color:FlightTheme.ink
                        }
                    }
                    Txt {
                        visible:typeof nav.route.jump_index==="number" && typeof nav.route.total_jumps==="number"
                        text:FlightTheme.number(nav.route.jump_index)+" из "+FlightTheme.number(nav.route.total_jumps)+" прыжков подтверждено"
                        size:12; color:FlightTheme.muted; Layout.fillWidth:true
                    }
                }
            }
            FlightFrame {
                visible:!nav.narrow
                Layout.fillWidth:true; Layout.fillHeight:true
                Layout.minimumHeight:184
                ColumnLayout {
                    anchors.fill:parent; anchors.margins:16; spacing:12
                    Txt { text:"ДЛИНА ПУТИ"; size:11; font.letterSpacing:1.3; color:FlightTheme.bright }
                    Repeater {
                        model:[{label:"Осталось по маршруту",value:nav.route.remaining_route_ly},
                               {label:"Пройдено",value:nav.route.flown_ly},
                               {label:"Длина плана",value:nav.route.route_length_ly}]
                        ColumnLayout {
                            required property var modelData
                            spacing:2; Layout.fillWidth:true
                            Txt { text:modelData.label; size:12; color:FlightTheme.muted; Layout.fillWidth:true }
                            Txt { text:FlightTheme.number(modelData.value," св. л."); size:22; font.family:FlightTheme.digits; strong:true; color:FlightTheme.bright; Layout.fillWidth:true }
                        }
                    }
                    Item { Layout.fillHeight:true }
                    Txt { text:"Расстояние по пути и расстояние до цели различаются."; size:12; color:FlightTheme.muted; Layout.fillWidth:true }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth:true; Layout.fillHeight:true
            Layout.minimumWidth:nav.narrow?260:300
            spacing:12
            FlightFrame {
                Layout.fillWidth:true; Layout.fillHeight:true
                Layout.minimumHeight:230
                fill:FlightTheme.well; cut:11
                ColumnLayout {
                    anchors.fill:parent; anchors.margins:8; spacing:0
                    RowLayout {
                        Layout.fillWidth:true; Layout.margins:8; spacing:8
                        Txt { text:nav.route.map_mode!=="spatial" ? "СХЕМА МАРШРУТА" : "ПРОСТРАНСТВЕННАЯ КАРТА"; size:11; font.letterSpacing:1; color:FlightTheme.bright; Layout.fillWidth:true; elide:Text.ElideRight; maximumLineCount:1 }
                        Txt { text:nav.route.map_mode!=="spatial" ? "БЕЗ XYZ" : "ПРОЕКЦИЯ XYZ"; size:10; color:FlightTheme.muted; visible:!nav.small }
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
                            Txt { text:"ВЫБРАНА СИСТЕМА";size:10;font.letterSpacing:1;color:FlightTheme.muted }
                            Txt { objectName:"flightSelectedNode";text:nav.selected.name || "—";size:17;strong:true;color:FlightTheme.bright;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                        }
                        ColumnLayout {
                            visible:!!nav.selected.star_class;spacing:3
                            Txt { text:"КЛАСС";size:10;font.letterSpacing:1;color:FlightTheme.muted }
                            Txt { text:nav.selected.star_class || "—";size:17;strong:true;color:FlightTheme.paper }
                        }
                        ColumnLayout {
                            visible:!nav.small;spacing:3
                            Txt { text:"ПРЕДЫДУЩИЙ ПЕРЕХОД";size:10;font.letterSpacing:.5;color:FlightTheme.muted }
                            Txt { text:FlightTheme.number(nav.selected.leg_ly," св. л.");size:17;strong:true;color:FlightTheme.paper }
                        }
                    }
                }
            }
            FlightFrame {
                Layout.fillWidth:true
                Layout.preferredHeight:details.implicitHeight+24
                ColumnLayout {
                    id:details; anchors.fill:parent;anchors.margins:12;spacing:7
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        Glyph { symbol:nav.route.status==="arrived" ? "check-circle" : "caret-right";color:nav.route.status==="arrived"?FlightTheme.good:FlightTheme.ink;Layout.preferredWidth:25;Layout.preferredHeight:25 }
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:2
                            Txt { text:nav.route.status==="arrived"?"МАРШРУТ ЗАВЕРШЁН":"СЛЕДУЮЩИЙ ПРЫЖОК";size:10;font.letterSpacing:1;color:FlightTheme.bright }
                            Txt { text:nav.route.status==="arrived"?(nav.route.destination || "Прибытие подтверждено"):(nav.route.next_system || "Не определён");size:20;strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                        }
                    }
                    Txt { visible:!!nav.route.reason_text;text:nav.route.reason_text || "";size:12;color:FlightTheme.caution;Layout.fillWidth:true }
                    RowLayout {
                        visible:nav.narrow;Layout.fillWidth:true;spacing:16
                        Repeater {
                            model:[{label:"ОСТАЛОСЬ ПО ПУТИ",value:nav.route.remaining_route_ly},
                                   {label:"ПРОЙДЕНО",value:nav.route.flown_ly},
                                   {label:"ДЛИНА ПЛАНА",value:nav.route.route_length_ly}]
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth:true;spacing:3
                                Txt { text:modelData.label;size:9;font.letterSpacing:.5;color:FlightTheme.muted;Layout.fillWidth:true }
                                Txt { text:FlightTheme.number(modelData.value," св. л.");size:16;strong:true;color:FlightTheme.bright;Layout.fillWidth:true }
                            }
                        }
                    }
                }
            }
        }
        FlightFrame {
            Layout.preferredWidth:nav.narrow?220:260
            Layout.fillHeight:true
            Layout.minimumHeight:230
            cut:11
            ColumnLayout {
                anchors.fill:parent;anchors.margins:12;spacing:8
                RowLayout {
                    Layout.fillWidth:true
                    Txt { text:"ЭТАПЫ МАРШРУТА";size:11;font.letterSpacing:1;color:FlightTheme.bright;Layout.fillWidth:true }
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
                        width:steps.width;implicitHeight:66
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
                            Glyph { symbol:step.modelData.current?"rocket":step.modelData.final?"flag":"circle";color:step.modelData.current?FlightTheme.bright:FlightTheme.ink;Layout.preferredWidth:20;Layout.preferredHeight:20 }
                            ColumnLayout {
                                Layout.fillWidth:true;spacing:3
                                Txt { text:step.modelData.name || "Неизвестная система";size:14;strong:step.modelData.current;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:2;elide:Text.ElideRight }
                                Txt { text:FlightTheme.nodeState(step.modelData);size:11;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                            }
                            Txt { visible:typeof step.modelData.leg_ly==="number";text:FlightTheme.number(step.modelData.leg_ly);size:12;color:FlightTheme.bright }
                        }
                    }
                }
                Txt { visible:nav.route.node_count>nav.nodes.length;text:"Показано "+nav.nodes.length+" из "+(nav.route.node_count||0)+" узлов; пропуски отмечены пунктиром.";size:11;color:FlightTheme.muted;Layout.fillWidth:true }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                ColumnLayout {
                    spacing:3;Layout.fillWidth:true
                    Txt { text:"ПО ПРЯМОЙ ДО ЦЕЛИ";size:10;font.letterSpacing:.7;color:FlightTheme.muted }
                    Txt { text:FlightTheme.number(nav.route.direct_to_destination_ly," св. л.");size:19;strong:true;color:FlightTheme.bright }
                }
                Txt { text:"Класс звезды не подтверждает достижимость или возможность заправки.";size:12;color:FlightTheme.muted;Layout.fillWidth:true }
            }
        }
    }
    }
}
