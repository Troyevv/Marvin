import QtQuick
import QtQuick.Window
import QtQuick.Controls.Basic
import QtQuick.Layouts

Window {
    id:command
    objectName:"flightCommandWindow"
    title:Theme.profile.toUpperCase()+" · Command"
    flags:Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    transientParent:null
    color:"transparent"
    visible:false
    property real availableWidth:1360
    property real availableHeight:800
    property real contentScale:1
    property bool engineeringOpen:false
    property string engineeringGoal:""
    property bool sourceExpanded:false
    property var scienceAtlas:null
    property var planTarget:null
    property string fromAtlas:""
    // Keep at most one page for the current flight. Reopening should not
    // instantiate the entire map and its delegates on the hotkey path.
    property bool loaded:false
    onFlightChanged:if(!flight.active && !visible) loaded=false
    property real exposure:1
    readonly property var flight:panel.flightView || ({})
    readonly property var ui:panel.flightUi || ({})
    readonly property string section:ui.section || "navigation"
    readonly property var sections:[
        {key:"navigation",title:"Навигация",glyph:"rocket"},
        {key:"missions",title:"Миссии",glyph:"list-checks"},
        {key:"research",title:"Исследования",glyph:"planet"},
        {key:"port",title:"Станции",glyph:"cube"},
        {key:"ship",title:"Корабль",glyph:"gear-six"},
        {key:"combat",title:"Бой",glyph:"crosshair"},
        {key:"advice",title:"Помощник",glyph:"pulse"},
        {key:"encyclopedia",title:"Энциклопедия",glyph:"book-open"}
    ]
    readonly property var currentSection:sections.find(s=>s.key===section) || sections[0]
    readonly property var destinations:({
        missions:{title:"Контракты и сроки",description:"Активные задания, подтверждённый прогресс и история изменений доступны в EDGPT.",action:"Открыть миссии",note:"Зачёт цели отображается только при подтверждении из игрового журнала."},
        research:{title:"Исследования и открытия",description:"Подтверждённые наблюдения за системами, телами и образцами доступны в общей хронологии EDGPT.",action:"Открыть хронологию",note:"Неизвестные виды и результаты анализа не достраиваются по числу сигналов."},
        port:{title:"Назначение и посещения",description:"События посещения систем и станций доступны в общей хронологии EDGPT.",action:"Открыть хронологию",note:"Старый снимок станции не подтверждает текущий запас, цену или доступность услуг."},
        ship:{title:"Корабль и оснащение",description:"Текущая известная конфигурация корабля, оборудование и материалы доступны в EDGPT.",action:"Открыть корабль",note:"Состояние оборудования сохраняет время исходного наблюдения."},
        combat:{title:"Подтверждённые боевые события",description:"Награды и подтверждённые боевые события доступны в общей хронологии EDGPT.",action:"Открыть хронологию",note:"Ваучер и выплата различаются; награда не доказывает зачёт конкретной миссии."},
        advice:{title:"Контекст вашего полёта",description:"В этом Command работает навигация. Личный справочник и сохранённые наблюдения доступны в EDGPT.",action:"Открыть справочник",note:"Порядок сдачи курьерских заданий и изменения адресов доступны в разделе «Миссии»."}
    })
    width:availableWidth
    height:availableHeight
    onClosing:close=> { close.accepted=false;panel.closeFlightCommand(); }
    onVisibleChanged: {
        if(visible) {
            loaded=true
            content.forceActiveFocus();
            if(panel.preferences.animations) opening.restart();
            else exposure=1;
        } else {
            opening.stop();exposure=1
            if(section==="encyclopedia" && page.item && (page.item.busy || page.item.atlasBusy))panel.stations.cancel()
            if(!flight.active) loaded=false
        }
    }
    NumberAnimation { id:opening;target:command;property:"exposure";from:0;to:1;duration:Theme.warm?440:300;easing.type:Easing.BezierSpline;easing.bezierCurve:[.2,.8,.2,1,1,1] }
    Shortcut { sequence:"Escape";context:Qt.WindowShortcut;enabled:command.visible;onActivated:{
        if(command.section==="encyclopedia" && page.item && page.item.form){page.item.restore();page.item.form=""}
        else if(command.section==="research" && page.item && page.item.closeDialog())return
        else panel.cancelFlightCommand()
    } }
    Item {
        id:content
        width:command.width/command.contentScale;height:command.height/command.contentScale
        scale:command.contentScale;transformOrigin:Item.TopLeft
        focus:true
        readonly property bool narrow:width<1430
        readonly property bool short:height<650

        // Grow the shell and reveal its contents through the same bounds.
        // Keep the close target at its final position throughout the opening.
        Item {
            id:reveal
            anchors.top:parent.top;anchors.right:parent.right
            width:content.width*(1-(1-command.exposure)*(Theme.warm?.7:.06))
            height:content.height*(1-(1-command.exposure)*(Theme.warm?.35:.12))
            clip:command.exposure<1
            FlightFrame {
                width:content.width;height:content.height;cut:22;prominent:true
                transform:Scale { xScale:reveal.width/content.width;yScale:reveal.height/content.height }
                opacity:Math.min(1,command.exposure*1.6)
            }
            ColumnLayout {
                readonly property int inset:content.short?15:22
                opacity:Math.max(0,(command.exposure-.35)/.65)
                x:reveal.width-content.width+inset;y:inset
                width:content.width-2*inset;height:content.height-2*inset
                spacing:content.short?5:9
                RowLayout {
                    Layout.fillWidth:true;spacing:14
                    RowLayout {
                        spacing:9
                        Glyph { symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:42;Layout.preferredHeight:42 }
                        Item {
                            // A nested layout propagates Segoe UI's minimum height
                            // past the emblem. Reserve the reference title box.
                            implicitWidth:heading.implicitWidth
                            implicitHeight:command.section==="research"?42:heading.implicitHeight
                            ColumnLayout {
                                id:heading;anchors.centerIn:parent;spacing:0
                                RowLayout {spacing:5
                                    Txt { text:"EDGPT";size:23;strong:true;font.letterSpacing:1.2;color:FlightTheme.paper }
                                    Txt { text:Theme.profile.toUpperCase();size:23;strong:true;font.letterSpacing:1.2;color:FlightTheme.ink }
                                }
                                Txt { visible:content.width>530;text:"COMMAND / БОРТОВОЙ ПОМОЩНИК";size:12;font.letterSpacing:1.45;color:FlightTheme.bright }
                            }
                        }
                    }
                    FlightTabs {
                        visible:!content.narrow;active:visible
                        Layout.fillWidth:true
                        sections:command.sections;selected:command.section
                    }
                    Item { visible:content.narrow;Layout.fillWidth:true }
                    FlightButton {
                        objectName:"flightCloseButton"
                        text:"Закрыть";glyph:"caret-left";hint:"Закрыть Command · Esc"
                        onClicked:panel.closeFlightCommand()
                    }
                }
                FlightTabs {
                    visible:content.narrow;active:visible
                    Layout.fillWidth:true
                    sections:command.sections;selected:command.section
                }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                RowLayout {
                    visible:command.flight.status!=="current"
                    Layout.fillWidth:true;spacing:8
                    Glyph { symbol:"info";color:FlightTheme.caution;Layout.preferredWidth:17;Layout.preferredHeight:17 }
                    Txt {
                        text:command.flight.reason_text || (command.flight.status==="last_known"?"Последние известные данные. Текущий игровой контекст не подтверждён.":"Актуальная игровая сессия ещё не подтверждена.")
                        color:FlightTheme.caution;size:13;Layout.fillWidth:true
                    }
                }
                FlightFrame {
                    id:guide
                    readonly property var progress:command.flight.guidance || ({})
                    readonly property var target:progress.target || ({})
                    visible:command.section==="navigation" && !!progress.target
                    Layout.fillWidth:true; implicitHeight:68; cut:9
                    RowLayout {
                        anchors.fill:parent; anchors.margins:10; spacing:10
                        Glyph { symbol:"flag";color:FlightTheme.ink }
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:2
                            Txt { objectName:"stationGuideTitle"; text:"Цель выбрана · "+(guide.target.system||"")+" · "+(guide.target.name||"");strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                            Txt {
                                objectName:"stationGuideStatus"
                                text: !command.flight.active ? "Нет подтверждения игровой сессии" :
                                    (panel.stations.state.guideError || (guide.target.clipboard==="failed"?"Не удалось скопировать систему · ":
                                    command.flight.guide_confirmation && guide.target.clipboard==="copied"?"Система скопирована · ":"") + (command.flight.guide_note||""))
                                maximumLineCount:2;elide:Text.ElideRight
                                color:FlightTheme.bright;size:14;Layout.fillWidth:true
                            }
                        }
                        FlightButton { text:"Снять цель";onClicked:panel.stations.release() }
                    }
                }
                Loader {
                    id:page
                    Layout.fillWidth:true;Layout.fillHeight:true
                    sourceComponent:command.section==="missions" || command.section==="advice" ? planPage : command.section==="ship" && command.engineeringOpen ? engineeringPage : command.section==="navigation" ? navigationPage : command.section==="encyclopedia" ? stationPage : command.section==="research" ? sciencePage : existingPage
                    active:command.loaded
                }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                RowLayout {
                    Layout.fillWidth:true;spacing:10
                    Glyph { symbol:command.flight.status==="current"?"check-circle":"clock";color:command.flight.status==="current"?FlightTheme.ink:FlightTheme.muted;Layout.preferredWidth:16;Layout.preferredHeight:16 }
                    Txt {
                        text:(command.flight.system || "Система неизвестна")+"  ·  "+(command.flight.commander || "Командир не определён")
                        size:14;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight
                    }
                    FlightButton {
                        visible:command.section==="navigation"
                        text:command.flight.plan_key?"Проверить план":"План сдачи";glyph:"list-checks"
                        selected:!!command.flight.plan_key
                        onClicked:panel.selectFlightSection("missions")
                    }
                    FlightButton { text:"Источники";glyph:"info";typeSize:14;selected:command.sourceExpanded;onClicked:command.sourceExpanded=!command.sourceExpanded }
                }
                ColumnLayout {
                    visible:command.sourceExpanded
                    Layout.fillWidth:true;spacing:5
                    Txt { text:"Игра → локальная телеметрия EDGPT. Время наблюдения: "+Theme.observationTime(command.flight.source_time);size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    RowLayout {
                        visible:command.section==="research"
                        Layout.fillWidth:true
                        Txt {
                            Layout.fillWidth:true;size:13;color:FlightTheme.bright
                            text:"Journal · Status.json · EDEXO. * Известная часть. ×5 — только при премии за первооткрытие."
                        }
                        FlightButton {text:"В журнал EDGPT";typeSize:12;onClicked:panel.openFlightSectionDetail("research")}
                    }
                    Txt { visible:command.section==="encyclopedia";text:"Journal содержит только локальные наблюдения. Spansh доступен по запросу с локального разрешения. Даты и ограничения приведены в досье.";size:14;color:FlightTheme.bright;Layout.fillWidth:true }
                    Txt { visible:command.section==="navigation";text:"Маршрут: "+Theme.observationTime((command.flight.route || {}).source_time)+"  ·  Подтверждённый переход: "+Theme.observationTime((command.flight.route || {}).progress_time);size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    Txt { visible:command.section==="navigation";text:"Выбор системы и масштаб меняют только просмотр. Маршрут в игре остаётся под вашим управлением.";size:14;color:FlightTheme.bright;Layout.fillWidth:true }
                }
            }
        }
    }
    Component {
        id:planPage
        FlightPlan {
            assistant:command.section==="advice"
            onEngineeringRequested:goal=>{
                command.engineeringGoal=goal
                command.engineeringOpen=true
                panel.selectFlightSection("ship")
            }
            flight:command.flight
            opened:command.visible
            onDestination:target=>{
                command.planTarget=target
                panel.selectFlightSection("encyclopedia")
            }
        }
    }
    Component {
        id:stationPage
        FlightStations {
            flight:command.flight
            initialPort:command.planTarget
            onPortConsumed:command.planTarget=null
            initialAtlas:command.scienceAtlas
            onAtlasConsumed:command.scienceAtlas=null
            onScienceRequested:bodyId=>{
                command.fromAtlas=bodyId
                panel.selectFlightSection("research")
            }
        }
    }
    Component {
        id:sciencePage
        TerminalCommand {
            Component.onCompleted:{
                exo.activate(command.fromAtlas)
                command.fromAtlas=""
            }
            onAtlasRequested:query=>{
                command.scienceAtlas=query
                panel.selectFlightSection("encyclopedia")
            }
        }
    }
    Component {
        id:engineeringPage
        FlightEngineering {
            initialGoal:command.engineeringGoal
            onGoalConsumed:command.engineeringGoal=""
        }
    }
    Component {
        id:navigationPage
        FlightNavigation { flight:command.flight;ui:command.ui }
    }
    Component {
        id:existingPage
        Flickable {
            id:handoff
            readonly property var destination:command.destinations[command.section] || ({})
            clip:true;contentWidth:width;contentHeight:Math.max(height,handoffFrame.height)
            boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:MarvinScrollBar {}
            FlightFrame {
                id:handoffFrame
                x:(handoff.width-width)/2;y:Math.max(0,(handoff.height-height)/2)
                width:Math.min(handoff.width,760);height:Math.max(300,handoffBody.implicitHeight+48)
                cut:14
                ColumnLayout {
                    id:handoffBody
                    anchors.fill:parent;anchors.margins:24;spacing:12
                    RowLayout {
                        Layout.fillWidth:true
                        Glyph { symbol:command.currentSection.glyph; color:FlightTheme.ink;Layout.preferredWidth:26;Layout.preferredHeight:26 }
                        Txt { text:command.currentSection.title.toUpperCase();size:14;font.letterSpacing:1.3;color:FlightTheme.bright;Layout.fillWidth:true }
                    }
                    Txt { text:destination.title || "";size:29;strong:true;color:FlightTheme.paper;Layout.fillWidth:true }
                    Txt { text:destination.description || "";size:16;color:FlightTheme.muted;Layout.fillWidth:true }
                    Item { Layout.fillHeight:true }
                    Txt { text:destination.note || "";size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    FlightButton {objectName:"openEngineering";visible:command.section==="ship";text:"Инженерия";onClicked:command.engineeringOpen=true}
                    FlightButton { text:destination.action || "Открыть EDGPT";glyph:"arrow-square-out";onClicked:panel.openFlightSectionDetail(command.section) }
                }
            }
        }
    }
}
