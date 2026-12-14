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
    property bool sourceExpanded:false
    property var scienceAtlas:null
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
        {key:"navigation",title:qsTranslate("FlightCommand", "Navigation"),glyph:"rocket"},
        {key:"missions",title:qsTranslate("FlightCommand", "Missions"),glyph:"list-checks"},
        {key:"research",title:qsTranslate("FlightCommand", "Research"),glyph:"planet"},
        {key:"port",title:qsTranslate("FlightCommand", "Stations"),glyph:"cube"},
        {key:"ship",title:qsTranslate("FlightCommand", "Ship"),glyph:"gear-six"},
        {key:"combat",title:qsTranslate("FlightCommand", "Combat"),glyph:"crosshair"},
        {key:"advice",title:qsTranslate("FlightCommand", "Assistant"),glyph:"pulse"},
        {key:"encyclopedia",title:qsTranslate("FlightCommand", "Encyclopaedia"),glyph:"book-open"}
    ]
    readonly property var currentSection:sections.find(s=>s.key===section) || sections[0]
    readonly property var destinations:({
        missions:{title:qsTranslate("FlightCommand", "Contracts and deadlines"),description:qsTranslate("FlightCommand", "See active missions, confirmed progress and changes in EDGPT."),action:qsTranslate("FlightCommand", "Open missions"),note:qsTranslate("FlightCommand", "Progress counts only when confirmed by the Journal.")},
        research:{title:qsTranslate("FlightCommand", "Exploration and discoveries"),description:qsTranslate("FlightCommand", "See confirmed systems, bodies and samples in the EDGPT timeline."),action:qsTranslate("FlightCommand", "Open timeline"),note:qsTranslate("FlightCommand", "Signal counts alone cannot identify species or analysis results.")},
        port:{title:qsTranslate("FlightCommand", "Destination and visits"),description:qsTranslate("FlightCommand", "See system and station visits in the EDGPT timeline."),action:qsTranslate("FlightCommand", "Open timeline"),note:qsTranslate("FlightCommand", "An old station snapshot cannot confirm current stock, prices or services.")},
        ship:{title:qsTranslate("FlightCommand", "Ship and Outfitting"),description:qsTranslate("FlightCommand", "See last known loadout, equipment and materials in EDGPT."),action:qsTranslate("FlightCommand", "Open ship"),note:qsTranslate("FlightCommand", "Equipment status retains the original observation time.")},
        combat:{title:qsTranslate("FlightCommand", "Confirmed combat events"),description:qsTranslate("FlightCommand", "See rewards and confirmed combat events in the EDGPT timeline."),action:qsTranslate("FlightCommand", "Open timeline"),note:qsTranslate("FlightCommand", "Vouchers and payouts are distinct. Rewards do not confirm mission progress.")},
        advice:{title:qsTranslate("FlightCommand", "Flight context"),description:qsTranslate("FlightCommand", "Command provides navigation. See your personal notebook and saved observations in EDGPT."),action:qsTranslate("FlightCommand", "Open notebook"),note:qsTranslate("FlightCommand", "Game plan management and suggested changes are currently unavailable.")}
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
                        ColumnLayout {
                            spacing:0
                            RowLayout {spacing:5
                                Txt { text:"EDGPT";size:23;strong:true;font.letterSpacing:1.2;color:FlightTheme.paper }
                                Txt { text:Theme.profile.toUpperCase();size:23;strong:true;font.letterSpacing:1.2;color:FlightTheme.ink }
                            }
                            Txt { visible:content.width>530;text:qsTranslate("FlightCommand", "COMMAND / FLIGHT ASSISTANT");size:12;font.letterSpacing:1.45;color:FlightTheme.bright }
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
                        text:qsTranslate("FlightCommand", "Close");glyph:"caret-left";hint:qsTranslate("FlightCommand", "Close Command · Esc")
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
                        text:command.flight.reason_text || (command.flight.status==="last_known"?qsTranslate("FlightCommand", "Last known data. Current game context unconfirmed."):qsTranslate("FlightCommand", "Active game session not yet confirmed."))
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
                            Txt { objectName:"stationGuideTitle"; text:qsTranslate("FlightCommand", "Target selected · ")+(guide.target.system||"")+" · "+(guide.target.name||"");strong:true;color:FlightTheme.paper;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight }
                            Txt {
                                objectName:"stationGuideStatus"
                                text: !command.flight.active ? qsTranslate("FlightCommand", "Game session unconfirmed") :
                                    (panel.stations.state.guideError || (guide.target.clipboard==="failed"?qsTranslate("FlightCommand", "Could not copy system · "):
                                    command.flight.guide_confirmation && guide.target.clipboard==="copied"?qsTranslate("FlightCommand", "System copied · "):"") + (command.flight.guide_note||""))
                                maximumLineCount:2;elide:Text.ElideRight
                                color:FlightTheme.bright;size:14;Layout.fillWidth:true
                            }
                        }
                        FlightButton { text:qsTranslate("FlightCommand", "Clear target");onClicked:panel.stations.release() }
                    }
                }
                Loader {
                    id:page
                    Layout.fillWidth:true;Layout.fillHeight:true
                    sourceComponent:command.section==="navigation" ? navigationPage : command.section==="encyclopedia" ? stationPage : command.section==="research" ? sciencePage : existingPage
                    active:command.loaded
                }
                Rectangle { Layout.fillWidth:true;height:1;color:FlightTheme.edge }
                RowLayout {
                    Layout.fillWidth:true;spacing:10
                    Glyph { symbol:command.flight.status==="current"?"check-circle":"clock";color:command.flight.status==="current"?FlightTheme.ink:FlightTheme.muted;Layout.preferredWidth:16;Layout.preferredHeight:16 }
                    Txt {
                        text:(command.flight.system || qsTranslate("FlightCommand", "System unknown"))+"  ·  "+(command.flight.commander || qsTranslate("FlightCommand", "Commander unknown"))
                        size:14;color:FlightTheme.muted;Layout.fillWidth:true;maximumLineCount:1;elide:Text.ElideRight
                    }
                    FlightButton { text:qsTranslate("FlightCommand", "Sources");glyph:"info";typeSize:14;selected:command.sourceExpanded;onClicked:command.sourceExpanded=!command.sourceExpanded }
                }
                ColumnLayout {
                    visible:command.sourceExpanded
                    Layout.fillWidth:true;spacing:5
                    Txt { text:qsTranslate("FlightCommand", "Game → local EDGPT telemetry. Observed: ")+Theme.observationTime(command.flight.source_time);size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    Txt { visible:command.section==="encyclopedia";text:qsTranslate("FlightCommand", "Journal contains only local observations. Spansh requires local permission for queries. See details for dates and limitations.");size:14;color:FlightTheme.bright;Layout.fillWidth:true }
                    Txt { visible:command.section==="navigation";text:qsTranslate("FlightCommand", "Route: ")+Theme.observationTime((command.flight.route || {}).source_time)+qsTranslate("FlightCommand", "  ·  Confirmed jump: ")+Theme.observationTime((command.flight.route || {}).progress_time);size:14;color:FlightTheme.muted;Layout.fillWidth:true }
                    Txt { visible:command.section==="navigation";text:qsTranslate("FlightCommand", "Selecting a system and zooming only change the view. You control the route in game.");size:14;color:FlightTheme.bright;Layout.fillWidth:true }
                }
            }
        }
    }
    Component {
        id:stationPage
        FlightStations {
            flight:command.flight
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
        FlightScience {
            flight:command.flight;ui:command.ui
            Component.onCompleted:{
                selected=command.fromAtlas
                command.fromAtlas=""
            }
            onAtlasRequested:query=>{
                command.scienceAtlas=query
                panel.selectFlightSection("encyclopedia")
            }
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
                    FlightButton { text:destination.action || qsTranslate("FlightCommand", "Open EDGPT");glyph:"arrow-square-out";onClicked:panel.openFlightSectionDetail(command.section) }
                }
            }
        }
    }
}
