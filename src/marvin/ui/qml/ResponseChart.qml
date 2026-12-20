import QtQuick
import QtQuick.Layouts
import QtQuick.Shapes
import QtQuick.Controls.Basic

ColumnLayout {
    id: chart
    required property var dataBlock
    required property int textSize
    property bool paintPlot: true
    readonly property var series: dataBlock.series || []
    readonly property var labels: dataBlock.labels || []
    readonly property bool ring: dataBlock.kind === "donut"
    readonly property bool bars: dataBlock.kind === "bar"
    readonly property bool horizontal: dataBlock.kind === "horizontal"
    readonly property var colors: Theme.warm
        ? ["#ffc275","#88cbd4","#cfb0ea","#e89b95","#a3ce91","#92a9d9","#dbb5b0","#b0a6de","#89d5bb","#adcada","#b5bd83","#d6a285"]
        : ["#8dcaff","#91dfc1","#c3a8f1","#f3b78e","#99a9ed","#db9faf","#9adbd4","#d9c994","#a5b4ce","#c9abd0","#b3cf8d","#dc9e84"]
    readonly property var range: {
        let lo=Infinity,hi=-Infinity,total=0,count=0;
        for (const s of series) for (const v of s.values) if (v!=null) {
            lo=Math.min(lo,v); hi=Math.max(hi,v); total+=v; count++;
        }
        if (!count) return {lo:0,hi:1,span:1,ticks:[],count:0,total:0};
        if (bars || horizontal) {lo=Math.min(0,lo);hi=Math.max(0,hi);}
        if (lo===hi) {const pad=Math.max(1,Math.abs(lo)*.1);lo-=pad;hi+=pad;}
        const rough=Math.max(Number.MIN_VALUE,(hi-lo)/3);
        const base=Math.pow(10,Math.floor(Math.log10(rough))) || rough;
        const step=([1,2,2.5,5,10].find(v=>v*base>=rough) || 10)*base;
        const lower=Math.floor(lo/step)*step, upper=Math.ceil(hi/step)*step;
        const ticks=Array.from({length:Math.min(7,1+Math.round((upper-lower)/step))},(_,i)=>lower+i*step);
        return {lo:lower,hi:upper,span:upper-lower,ticks:ticks,count:count,total:total};
    }
    function number(v) { return v == null ? "—" : panel.formatNumber(v,6); }
    readonly property bool signedBars: (bars || horizontal) && series.some(s=>s.values.some(v=>v!=null && v<0))
    function valueText(v) { return (signedBars && v>0 ? "+" : "") + number(v) + (v!=null && dataBlock.unit ? " "+dataBlock.unit : ""); }
    // ToolTip uses AutoText. Keep all model-supplied labels and units inert.
    function tip(text) {
        return "<span>" + text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;") + "</span>"
    }
    function tint(c, alpha) { return Qt.rgba(c.r,c.g,c.b,alpha); }
    spacing: 8
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: chart.dataBlock.title || ""; size: chart.textSize+3; strong: true }
        Txt { text: chart.dataBlock.unit || ""; size: chart.textSize-2; color: Theme.muted }
    }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height
        spacing: 13
        Repeater {
            model: chart.ring ? chart.labels : chart.series.map(s=>s.name)
            Row {
                required property int index; required property string modelData
                spacing: 6
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: chart.ring ? 8 : 16; height: chart.ring ? 8 : 3
                    radius: Theme.warm ? 1 : height/2; color: chart.colors[index]
                }
                Txt { width: Math.min(implicitWidth,chart.width-40); text: modelData; size: Math.max(13,chart.textSize-2); color: Theme.muted }
            }
        }
    }
    Item {
        id: plot
        visible: !chart.ring && !chart.horizontal && chart.range.count>0
        Layout.fillWidth: true; implicitHeight: Math.min(235,Math.max(168,width*.33))
        FontMetrics { id: measure; font.family: Theme.family; font.pixelSize: Math.max(12,chart.textSize-3) }
        readonly property real inset: Math.max(34,...chart.range.ticks.map(v=>measure.advanceWidth(chart.number(v))+12))
        readonly property real span: Math.max(1,width-inset-14)
        readonly property real topPad: 9
        readonly property real bottomY: height-30
        readonly property real step: span / Math.max(1,chart.labels.length)
        function px(i) { return inset+(i+.5)*step; }
        function py(v) { return bottomY-(v-chart.range.lo)/chart.range.span*(bottomY-topPad); }
        function groups(values) {
            const result=[]; let run=[];
            for (let i=0;i<values.length;i++) {
                if (values[i]!=null) run.push({sample:i,value:values[i]});
                else if (run.length) {result.push(run);run=[];}
            }
            if (run.length) result.push(run);
            return result;
        }
        Repeater {
            model: chart.range.ticks
            Item {
                required property real modelData
                y: plot.py(modelData)
                width: plot.width
                Rectangle { x:plot.inset; width:plot.span; height:chart.signedBars && parent.modelData===0 ? 1.5 : 1; color:chart.signedBars && parent.modelData===0 ? Theme.muted : Theme.border; opacity: .7 }
                Txt { width: plot.inset-9; anchors.verticalCenter: parent.top; horizontalAlignment: Text.AlignRight;
                    text:chart.number(parent.modelData); size:measure.font.pixelSize; color:Theme.muted }
            }
        }
        Repeater {
            model: chart.labels.length
            Txt {
                required property int index
                readonly property int stride: Math.max(1,Math.ceil(chart.labels.length / Math.max(1,Math.floor(plot.span/72))))
                visible: index % stride===0
                width: Math.min(plot.span,Math.max(48,plot.step*stride))
                x: Math.max(plot.inset,Math.min(plot.width-width,plot.px(index)-width/2)); y: plot.bottomY+8
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.NoWrap; elide: Text.ElideRight
                text: chart.labels[index]; size: measure.font.pixelSize; color: Theme.muted
            }
        }
        Repeater {
            model: plot.visible && chart.paintPlot ? chart.series.length : 0
            Item {
                id: lineSeries
                required property int index
                anchors.fill: parent
                readonly property var values: chart.series[index]?.values || []
                readonly property color ink: chart.colors[index]
                Repeater {
                    model: chart.bars ? lineSeries.values.length : 0
                    Rectangle {
                        id: columnBar
                        required property int index
                        readonly property var value: lineSeries.values[index]
                        readonly property real zeroY: plot.py(0)
                        visible: value!=null
                        width: Math.max(1,Math.min(64,plot.step*.75/chart.series.length)*.90)
                        x: plot.px(index)+(lineSeries.index-(chart.series.length-1)/2)*(width/.90)-width/2
                        y: Math.min(zeroY,plot.py(value??0))
                        height: Math.max(1.5,Math.abs(zeroY-plot.py(value??0)))
                        radius: Math.min(Theme.warm ? 3 : 6,height/2,width/2); antialiasing: true
                        readonly property bool negative: value!=null && value<0
                        border.width: negative ? 1.4 : 0; border.color:lineSeries.ink
                        gradient: Gradient {
                            GradientStop { position: 0; color: columnBar.negative ? chart.tint(lineSeries.ink,.09) : lineSeries.ink }
                            GradientStop { position: 1; color: chart.tint(lineSeries.ink,columnBar.negative ? .24 : .52) }
                        }
                    }
                }
                Repeater {
                    model: chart.bars ? [] : plot.groups(lineSeries.values)
                    Item {
                        id: segment
                        required property var modelData
                        anchors.fill: parent
                        readonly property string line: modelData.map((p,i)=>(i?"L":"M")+plot.px(p.sample)+" "+plot.py(p.value)).join(" ")
                        Shape {
                            anchors.fill: parent; preferredRendererType: Shape.CurveRenderer
                            ShapePath {
                                strokeWidth: -1
                                fillGradient: LinearGradient {
                                    x1: 0;y1: plot.topPad;x2:0;y2:plot.bottomY
                                    GradientStop { position:0; color: chart.tint(lineSeries.ink,Theme.warm ? .21 : .28) }
                                    GradientStop { position:1; color: chart.tint(lineSeries.ink,.015) }
                                }
                                PathSvg { path: segment.line + " L"+plot.px(segment.modelData[segment.modelData.length-1].sample)+" "+plot.bottomY+" L"+plot.px(segment.modelData[0].sample)+" "+plot.bottomY+" Z" }
                            }
                            ShapePath {
                                fillColor: "transparent"; strokeColor: lineSeries.ink
                                strokeWidth: Theme.warm ? 2.2 : 2.6; joinStyle: ShapePath.RoundJoin; capStyle: ShapePath.RoundCap
                                PathSvg { path: segment.line }
                            }
                        }
                        Repeater {
                            model: chart.labels.length<18 || segment.modelData.length===1 ? segment.modelData : []
                            Rectangle {
                                required property var modelData
                                x:plot.px(modelData.sample)-width/2; y:plot.py(modelData.value)-height/2; width:6; height:6
                                color: Theme.surface; border.color: lineSeries.ink; border.width: 1.6
                                radius: Theme.warm ? 1 : 3; rotation: Theme.warm ? 45 : 0; antialiasing: true
                            }
                        }
                    }
                }
            }
        }
        HoverHandler { id:pointer }
        readonly property int inspected: pointer.hovered && pointer.point.position.x>=inset
            ? Math.max(0,Math.min(chart.labels.length-1,Math.floor((pointer.point.position.x-inset)/step))) : -1
        Rectangle {
            visible: plot.inspected>=0; x:plot.px(plot.inspected);y:plot.topPad;width:1;height:plot.bottomY-y
            color:Theme.muted; opacity:.75
        }
        Rectangle {
            visible: plot.inspected>=0
            width: Math.min(plot.width,caption.implicitWidth+20); height: caption.implicitHeight+12
            x: Math.max(0,Math.min(plot.width-width,plot.px(plot.inspected)+10));y:4
            color: Theme.raised; border.color: Theme.border; radius: 7
            Txt { id:caption; width:parent.width-20; anchors.centerIn:parent; size:13
                text:plot.inspected<0 ? "" : chart.labels[plot.inspected]+"\n"+chart.series.map(s=>s.name+"   "+chart.valueText(s.values[plot.inspected])).join("\n") }
        }
    }
    Item {
        id: ringPlot
        visible: chart.ring && chart.range.count>0
        Layout.fillWidth: true; implicitHeight: 160
        readonly property real r: Math.min(64,width*.32)
        readonly property var weights: chart.series[0]?.values || []
        function angle(i) { return weights.slice(0,i).reduce((a,v)=>a+(v??0),0)/Math.max(Number.MIN_VALUE,chart.range.total)*360; }
        function category(x,y) {
            const dx=x-width/2,dy=y-height/2,d=Math.hypot(dx,dy);
            if (d<r-10 || d>r+10 || !chart.range.total) return -1;
            const a=(Math.atan2(dy,dx)*180/Math.PI+450)%360;
            return weights.findIndex((v,i)=>v>0 && angle(i+1)>a);
        }
        Rectangle {
            anchors.centerIn: parent
            width: 2*ringPlot.r+14; height: width; radius: width/2
            color:"transparent"; border.color:Theme.border; border.width:14; antialiasing:true
        }
        Repeater {
            model: ringPlot.visible && chart.paintPlot ? ringPlot.weights.length : 0
            Shape {
                id: slice
                required property int index
                anchors.fill: parent
                preferredRendererType: Shape.CurveRenderer
                ShapePath {
                    strokeWidth: ringPlot.chosen===slice.index ? 18 : 14; strokeColor: chart.colors[slice.index]
                    fillColor:"transparent"; capStyle: ShapePath.FlatCap
                    PathAngleArc { centerX:ringPlot.width/2;centerY:ringPlot.height/2;radiusX:ringPlot.r;radiusY:ringPlot.r
                        startAngle:ringPlot.angle(slice.index)-90; sweepAngle:Math.max(0,ringPlot.angle(slice.index+1)-ringPlot.angle(slice.index)-.8) }
                }
            }
        }
        HoverHandler { id:ringHover }
        readonly property int chosen:ringHover.hovered?category(ringHover.point.position.x,ringHover.point.position.y):-1
        Column {
            anchors.centerIn:parent
            Txt { width:2*ringPlot.r-20; horizontalAlignment:Text.AlignHCenter; strong:true;size:chart.textSize+6;
                text:chart.number(ringPlot.chosen<0?chart.range.total:ringPlot.weights[ringPlot.chosen]) }
            Txt { width:2*ringPlot.r-20; horizontalAlignment:Text.AlignHCenter;size:13;color:Theme.muted;
                text:ringPlot.chosen<0 ? "Всего" : chart.labels[ringPlot.chosen]; elide:Text.ElideRight; maximumLineCount:1 }
        }
        ToolTip.visible:ringPlot.chosen>=0;ToolTip.text:ringPlot.chosen<0?"":chart.tip(chart.labels[ringPlot.chosen]+" · "+chart.valueText(ringPlot.weights[ringPlot.chosen]))
    }
    Repeater {
        model: chart.horizontal ? chart.labels.length : 0
        ColumnLayout {
            id: row
            required property int index
            Layout.fillWidth: true; spacing: 4
            Txt { Layout.fillWidth: true; text: chart.labels[row.index]; size: chart.textSize-1 }
            Repeater {
                model: chart.series
                RowLayout {
                    id: line
                    required property var modelData;required property int index
                    readonly property var value: modelData.values[row.index]
                    readonly property color seriesInk: chart.colors[index]
                    Layout.fillWidth: true
                    Rectangle {
                        Layout.fillWidth:true;implicitHeight:9;radius:4; color: Theme.raised
                        Rectangle { x: parent.width*(Math.min(line.value ?? 0,0)-chart.range.lo)/chart.range.span
                            width: line.value == null ? 0 : Math.max(1,parent.width*Math.abs(line.value)/chart.range.span)
                            height:parent.height;radius:Math.min(width/2,4); color:line.value<0 ? chart.tint(line.seriesInk,.22) : line.seriesInk;antialiasing:true
                            border.width:line.value<0 ? 1 : 0; border.color:chart.colors[line.index] }
                    }
                    Txt { text: chart.valueText(line.value); size:chart.textSize-2; horizontalAlignment:Text.AlignRight; Layout.minimumWidth:64 }
                    HoverHandler { id: barHover }
                    ToolTip.visible: barHover.hovered; ToolTip.text: chart.tip(line.modelData.name+" · "+chart.valueText(line.value))
                }
            }
        }
    }
    Txt { visible:!chart.range.count; text:"Нет измерений";color:Theme.muted;size:chart.textSize-1 }
}
