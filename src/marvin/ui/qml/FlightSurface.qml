import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

FlightFrame {
    id:root
    required property var body
    required property var sample
    required property bool active
    required property bool compact
    signal overview()
    readonly property var pos:active && sample.current && body.separation || ({})
    readonly property bool measured:typeof pos.nearest_m==="number"
    readonly property bool known:typeof sample.distance_m==="number"
    readonly property int remaining:measured && known ? Math.max(0,sample.distance_m-pos.nearest_m) : 0
    readonly property bool complete:sample.state==="complete"
    readonly property bool skipped:(body.skipped_genera||[]).includes(sample.genus)
    readonly property bool canMark:!!sample.genus && ((body.genera||[]).some(g=>g.token===sample.genus)||!!sample.stage)
    readonly property var count:sample.stage ? sample.progress : 0
    property string feedback:""
    readonly property string selection:[body.system_address,body.body_id,sample.genus,sample.id].join("/")
    onSelectionChanged:feedback=""
    Connections {
        target:panel.stations
        function onSurfaceMarked(ok){root.feedback=ok?qsTranslate("FlightSurface", "Marker saved"):qsTranslate("FlightSurface", "Context changed · select again")}
    }
    function next(){
        if(complete)return qsTranslate("FlightSurface", "Analysis complete. Choose another genus or continue flying.")
        if(body.skipped || skipped)return qsTranslate("FlightSurface", "Skipped by choice. You can return later.")
        if(sample.state==="interrupted")return qsTranslate("FlightSurface", "Cycle interrupted. Verify samples in game.")
        if(count===null)return qsTranslate("FlightSurface", "Cycle start missing. Sample count unknown.")
        if(count===3)return qsTranslate("FlightSurface", "Third sample recorded. Awaiting Analyse.")
        if(!count)return body.dss?qsTranslate("FlightSurface", "Check the DSS filter and survey from your ship or SRV. Disembark to sample."):qsTranslate("FlightSurface", "Use DSS to identify the genus. The signal area does not give an exact position.")
        if(!measured)return pos.reason==="missing_sample_position"?qsTranslate("FlightSurface", "Sample location uncertain. Check distance with the scanner."):qsTranslate("FlightSurface", "No recent location on this body. Check scanner.")
        if(!known)return qsTranslate("FlightSurface", "Species distance unknown. Check scanner.")
        return remaining?qsTranslate("FlightSurface", "Move away from the nearest sample."):qsTranslate("FlightSurface", "Threshold reached. Check genetic diversity with the Genetic Sampler.")
    }
    component Note:Txt { Layout.fillWidth:true;size:root.compact?13:15;color:FlightTheme.muted }
    Flickable {
        anchors.fill:parent;anchors.margins:root.compact?10:16
        clip:true;contentWidth:width;contentHeight:field.implicitHeight
        boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
        ColumnLayout {
            id:field;width:parent.width-5;spacing:root.compact?7:12
            RowLayout {
                Note {text:qsTranslate("FlightSurface", "GENETIC SAMPLER");size:root.compact?12:14;font.letterSpacing:.7;color:FlightTheme.bright}
                Txt {visible:field.width>280;text:qsTranslate("FlightSurface", "SCAN ORGANIC");size:11;color:FlightTheme.muted}
            }
            RowLayout {
                Layout.fillWidth:true;spacing:root.compact?4:12
                Item {
                    Layout.preferredWidth:Math.min(178,field.width*.47)
                    Layout.preferredHeight:width
                    Canvas {
                        anchors.fill:parent
                        property real ratio:root.measured && root.known ? Math.min(1,root.pos.nearest_m/root.sample.distance_m) : 0
                        property color accent:root.measured && root.known && !root.remaining?FlightTheme.good:FlightTheme.ink
                        onRatioChanged:requestPaint()
                        onAccentChanged:requestPaint()
                        onPaint:{
                            const c=getContext("2d"),r=width*.41,start=.75*Math.PI,end=1.5*Math.PI
                            c.reset();c.translate(width/2,height/2)
                            c.strokeStyle=FlightTheme.edge.toString();c.lineWidth=width*.038
                            c.beginPath();c.arc(0,0,r,start,start+end);c.stroke()
                            c.strokeStyle=accent.toString()
                            if(ratio>0){c.beginPath();c.arc(0,0,r,start,start+end*ratio);c.stroke()}
                            c.lineWidth=1;c.rotate(start);c.beginPath()
                            for(let i=0;i<=54;++i){
                                c.moveTo(r+width*.04,0);c.lineTo(r+width*(i%6?.058:.085),0);c.rotate(end/54)
                            }
                            c.stroke()
                        }
                    }
                    Column {
                        anchors.centerIn:parent;width:parent.width*.73
                        Txt {objectName:"sampleRange";width:parent.width;horizontalAlignment:Text.AlignHCenter;text:FlightTheme.number(root.pos.nearest_m,qsTranslate("FlightSurface", " m"));strong:true;color:FlightTheme.paper;size:Math.min(26,parent.width*.24);fontSizeMode:Text.HorizontalFit;minimumPixelSize:12}
                        Txt {width:parent.width;horizontalAlignment:Text.AlignHCenter;text:qsTranslate("FlightSurface", "from sample");size:root.compact?10:13;color:FlightTheme.muted}
                    }
                }
                ColumnLayout {
                    spacing:4;Layout.fillWidth:true
                    Note {text:!root.measured || !root.known?qsTranslate("FlightSurface", "Spacing"):root.remaining?qsTranslate("FlightSurface", "Move further"):qsTranslate("FlightSurface", "Threshold reached");color:FlightTheme.bright;strong:true}
                    Note {text:root.measured && root.known?FlightTheme.number(root.remaining,qsTranslate("FlightSurface", " m")):FlightTheme.number(root.sample.distance_m,qsTranslate("FlightSurface", " m"));size:root.compact?19:25;strong:true;color:FlightTheme.paper}
                    Note {text:!root.known?qsTranslate("FlightSurface", "Unknown distance"):root.measured?qsTranslate("FlightSurface", "Threshold ")+root.sample.distance_m+qsTranslate("FlightSurface", " m"):qsTranslate("FlightSurface", "Species distance");size:12}
                }
            }
            Note {objectName:"sampleProgress";text:root.complete?qsTranslate("FlightSurface", "3 of 3 · collected"):root.count===null?qsTranslate("FlightSurface", "Count unknown"):root.count+qsTranslate("FlightSurface", " of 3 samples");size:root.compact?18:22;strong:true;color:root.complete?FlightTheme.good:FlightTheme.paper}
            Note {text:root.next()}
            RowLayout {
                Layout.fillWidth:true;spacing:4
                Repeater {
                    model:["Log","Sample","Analyse"]
                    ColumnLayout {
                        required property string modelData
                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:3
                        Rectangle {Layout.fillWidth:true;implicitHeight:4;color:(root.sample.steps||[]).some(s=>s.event===parent.modelData)?FlightTheme.ink:FlightTheme.edge}
                        Txt {text:parent.modelData;color:FlightTheme.bright;size:12}
                    }
                }
            }
            Note {visible:root.measured && (root.pos.distances_m||[]).length>1;text:qsTranslate("FlightSurface", "To samples  ")+(root.pos.distances_m||[]).join(qsTranslate("FlightSurface", " m   ·   "))+qsTranslate("FlightSurface", " m");size:13}
            Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
            FlightButton {
                objectName:"sampleGenus";Layout.fillWidth:true;visible:root.canMark && (!root.complete || root.skipped)
                enabled:root.active;text:root.skipped?qsTranslate("FlightSurface", "Restore genus"):qsTranslate("FlightSurface", "Skip genus")
                background:FlightFrame {arrow:true;cut:13;selected:true;focused:parent.visualFocus;lit:parent.hovered}
                onClicked:panel.stations.markSurface(root.body.system_address,root.body.body_id,root.sample.genus,!root.skipped)
            }
            FlightButton {objectName:"sampleBody";Layout.fillWidth:true;enabled:root.active;text:root.body.skipped?qsTranslate("FlightSurface", "Restore body"):qsTranslate("FlightSurface", "Skip body");onClicked:panel.stations.markSurface(root.body.system_address,root.body.body_id,"",!root.body.skipped)}
            Note {visible:!!root.feedback;text:root.feedback;size:12}
            FlightButton {text:qsTranslate("FlightSurface", "System analysis");glyph:"planet";onClicked:root.overview()}
            Note {text:qsTranslate("FlightSurface", "Journal · Status · EDEXO\nBase price excluding bonuses");size:12}
        }
    }
}
