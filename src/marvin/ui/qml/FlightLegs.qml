import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

FlightFrame {
    id:graph
    property var nodes:[]
    property string selection:""
    readonly property var legs:nodes.filter(node=>node.index>0)
    readonly property real peak:Math.max(0,...legs.map(node=>node.leg_ly || 0))
    function reveal() {
        const index=legs.findIndex(n=>n.key===selection)
        if(index>=0) chart.positionViewAtIndex(index,ListView.Contain)
    }
    onSelectionChanged:Qt.callLater(reveal)
    Component.onCompleted:Qt.callLater(reveal)
    ColumnLayout {
        anchors.fill:parent;anchors.margins:12;spacing:5
        Txt { text:qsTranslate("FlightLegs", "LEG DISTANCES  ·  LY");size:13;font.letterSpacing:1;color:FlightTheme.bright;Layout.fillWidth:true }
        Item {
            Layout.fillWidth:true;Layout.fillHeight:true
            Repeater {
                model:4
                Rectangle { required property int index;width:parent.width;height:1;y:(parent.height-24)*index/3+4;color:FlightTheme.edge;opacity:.5 }
            }
            Txt { visible:!graph.legs.length;anchors.centerIn:parent;text:qsTranslate("FlightLegs", "No leg data");size:15;color:FlightTheme.muted }
            ListView {
                id:chart;objectName:"flightLegs";anchors.fill:parent;clip:true
                orientation:ListView.Horizontal;boundsBehavior:Flickable.StopAtBounds
                model:graph.legs
                ScrollBar.horizontal:MarvinScrollBar {}
                delegate:ItemDelegate {
                    id:bar
                    required property var modelData
                    readonly property bool selected:modelData.key===graph.selection
                    readonly property bool known:typeof modelData.leg_ly==="number"
                    objectName:"flightLeg_"+modelData.index
                    width:Math.max(94,chart.width/Math.max(1,chart.count));height:chart.height
                    hoverEnabled:true
                    Accessible.name:(modelData.name || qsTranslate("FlightLegs", "System"))+" · "+FlightTheme.number(modelData.leg_ly,qsTranslate("FlightLegs", " ly"))
                    onClicked:panel.selectFlightNode(modelData.key)
                    background:Rectangle {
                        color:bar.selected || bar.hovered ? Qt.rgba(FlightTheme.ink.r,FlightTheme.ink.g,FlightTheme.ink.b,bar.down?.24:.11):"transparent"
                        border.width:bar.visualFocus || bar.selected?1:0;border.color:bar.visualFocus?FlightTheme.paper:FlightTheme.ink
                    }
                    Rectangle {
                        width:Math.min(48,parent.width*.42)
                        anchors.horizontalCenter:parent.horizontalCenter
                        anchors.bottom:caption.top;anchors.bottomMargin:2
                        height:bar.known && graph.peak>0?Math.max(0,parent.height-46)*bar.modelData.leg_ly/graph.peak:0
                        gradient:Gradient {
                            GradientStop { position:0;color:bar.modelData.state==="visited" || bar.modelData.current ? FlightTheme.good:FlightTheme.bright }
                            GradientStop { position:.78;color:FlightTheme.edge }
                            GradientStop { position:1;color:FlightTheme.surface }
                        }
                        border.color:FlightTheme.ink;border.width:height>1?1:0
                        Txt { anchors.horizontalCenter:parent.horizontalCenter;anchors.bottom:parent.top;size:14;strong:true;color:FlightTheme.paper;text:FlightTheme.number(bar.modelData.leg_ly) }
                    }
                    Txt { id:caption;anchors.bottom:parent.bottom;anchors.bottomMargin:3;width:parent.width-8;anchors.horizontalCenter:parent.horizontalCenter
                        horizontalAlignment:Text.AlignHCenter;size:14;color:bar.selected?FlightTheme.bright:FlightTheme.paper;text:bar.modelData.name || "—";maximumLineCount:1;elide:Text.ElideRight }
                }
            }
        }
    }
}
