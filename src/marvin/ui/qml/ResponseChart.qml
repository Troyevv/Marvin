import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Card {
    id: chart
    required property var dataBlock
    required property int textSize
    readonly property var series: dataBlock.series || []
    readonly property var labels: dataBlock.labels || []
    readonly property bool ring: dataBlock.kind === "donut"
    readonly property bool horizontal: dataBlock.kind === "horizontal"
    readonly property var seriesColors: [Theme.blue, "#91d4b3", "#c49de7", "#e9a498", "#99a9ed", "#cdd48a", "#a6d6d9", "#d6b997", "#ecadb9", "#9ea79a", "#c5bae1", "#f0d699"]
    readonly property var domain: {
        let lo=0, hi=0, total=0, count=0;
        for (const s of series) for (const value of s.values) {
            if (value == null) continue;
            lo=Math.min(lo,value); hi=Math.max(hi,value); total+=value; count++;
        }
        return {lo:lo, hi:hi, span:hi-lo || 1, total:total, count:count};
    }
    property int inspection: -1
    function valueText(value) { return value == null ? "—" : value.toLocaleString(Qt.locale("ru_RU"),"g",6) + (dataBlock.unit ? " " + dataBlock.unit : ""); }
    function inspectAt(x,y) {
        if (!ring) return Math.max(0,Math.min(labels.length-1,Math.floor((x-plot.axisInset)/plot.drawWidth*labels.length)));
        const dx=x-plot.width/2, dy=y-plot.height/2, radius=Math.hypot(dx,dy);
        if (radius < plot.radius*.58 || radius > plot.radius || domain.total<=0) return -1;
        let fraction=((Math.atan2(dy,dx)+Math.PI*2.5)%(Math.PI*2))/(2*Math.PI)*domain.total;
        for (let i=0;i<labels.length;i++) {fraction-=series[0].values[i] || 0; if (fraction<0) return i;}
        return -1;
    }
    pad: 12; spacing: 8; color: Theme.bg
    onDataBlockChanged: { inspection=-1; if (plot.available) plot.requestPaint(); }
    Txt { Layout.fillWidth: true; size: chart.textSize + 1; strong: true; text: chart.dataBlock.title || "" }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 10
        Repeater {
            model: chart.ring ? chart.labels : chart.series.map(s=>s.name)
            Row {
                required property int index; required property string modelData
                spacing: 5
                Rectangle { anchors.verticalCenter: parent.verticalCenter; width: 8; height: 8; radius: 3; color: chart.seriesColors[index] }
                Txt { width: Math.min(implicitWidth,chart.width-52); text: modelData; size: chart.textSize-2; color: Theme.muted }
            }
        }
    }
    Canvas {
        id: plot
        visible: !chart.horizontal && chart.domain.count>0
        Layout.fillWidth: true; implicitHeight: 160
        antialiasing: true
        readonly property int axisInset: Math.min(84,Math.max(42,width*.2))
        readonly property real drawWidth: Math.max(1,width-axisInset-12)
        readonly property real radius: Math.min(width*.42,height*.46)
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()
        Connections { target: chart; function onSeriesColorsChanged() { plot.requestPaint(); } }
        HoverHandler {
            id: pointer
            onPointChanged: if (hovered) chart.inspection=chart.inspectAt(point.position.x,point.position.y)
            onHoveredChanged: if (!hovered) chart.inspection=-1
        }
        onPaint: {
            const ctx=getContext("2d"); ctx.reset();
            if (!chart.series.length || !visible) return;
            const d=chart.domain;
            ctx.font="12px '" + Theme.family + "'";
            if (chart.ring) {
                let angle=-Math.PI/2;
                ctx.lineWidth=radius*.40;
                ctx.strokeStyle=Theme.border;ctx.beginPath();ctx.arc(width/2,height/2,radius*.79,0,Math.PI*2);ctx.stroke();
                chart.series[0].values.forEach((v,i)=>{
                    if (v==null || v<=0) return;
                    const next=angle+2*Math.PI*v/d.total;ctx.beginPath();ctx.strokeStyle=chart.seriesColors[i];
                    ctx.arc(width/2,height/2,radius*.79,angle,next);ctx.stroke();angle=next;
                });
                ctx.fillStyle=Theme.text;ctx.textAlign="center";ctx.fillText(chart.valueText(d.total),width/2,height/2+4);
                return;
            }
            const n=chart.labels.length, bottom=height-28, top=12, h=bottom-top;
            const y=v=>bottom-(v-d.lo)/d.span*h;
            for (let j=0;j<3;j++) {
                const value=d.lo+d.span*j/2, py=y(value);
                ctx.strokeStyle=Theme.border;ctx.beginPath();ctx.moveTo(axisInset,py);ctx.lineTo(width-9,py);ctx.stroke();
                ctx.fillStyle=Theme.muted;ctx.textAlign="right";ctx.fillText(chart.valueText(value),axisInset-6,py+4,axisInset-8);
            }
            const step=drawWidth/n, x=i=>axisInset+(i+.5)*step;
            chart.series.forEach((s,k)=>{
                ctx.strokeStyle=chart.seriesColors[k];ctx.fillStyle=chart.seriesColors[k];ctx.lineWidth=2;
                let previous=null;
                for (let i=0;i<n;i++) {
                    const v=s.values[i]; if (v==null) {previous=null;continue;}
                    if (chart.dataBlock.kind==="bar") {
                        const w=step*.8/chart.series.length;
                        ctx.fillRect(x(i)-.4*step+k*w,Math.min(y(0),y(v)),Math.max(.65,w*.9),Math.max(1,Math.abs(y(v)-y(0))));
                    } else {
                        if (previous!==null) {ctx.beginPath();ctx.moveTo(x(i-1),y(previous));ctx.lineTo(x(i),y(v));ctx.stroke();}
                        if (n<24 || previous===null || i===n-1) {ctx.beginPath();ctx.arc(x(i),y(v),2.5,0,Math.PI*2);ctx.fill();}
                    }
                    previous=v;
                }
            });
            const stride=Math.ceil(n/Math.max(1,Math.floor(drawWidth/70)));
            ctx.fillStyle=Theme.muted;ctx.textAlign="center";
            for(let i=0;i<n;i+=stride) ctx.fillText(chart.labels[i],Math.max(axisInset+20,Math.min(width-25,x(i))),height-6,Math.min(80,drawWidth));
        }
        Rectangle {
            visible: chart.inspection>=0 && pointer.hovered
            color: Theme.raised; border.color: Theme.border; radius: 5
            width: Math.min(plot.width,tip.implicitWidth+16); height: tip.implicitHeight+10
            x: Math.max(0,Math.min(plot.width-width,pointer.point.position.x+8))
            y: Math.max(0,Math.min(plot.height-height,pointer.point.position.y-height))
            Txt {
                id: tip; anchors.centerIn: parent; width: parent.width-16; size: 12
                text: chart.inspection<0 ? "" : chart.labels[chart.inspection]+"\n"+chart.series.map(s=>s.name+"  "+chart.valueText(s.values[chart.inspection])).join("\n")
            }
        }
    }
    Repeater {
        model: chart.horizontal ? chart.labels.length : 0
        ColumnLayout {
            id: row
            required property int index
            Layout.fillWidth: true; spacing: 3
            Txt { Layout.fillWidth: true; text: chart.labels[row.index]; strong: true; size: chart.textSize-1 }
            Repeater {
                model: chart.series
                RowLayout {
                    id: line
                    required property var modelData
                    required property int index
                    readonly property var value: modelData.values[row.index]
                    Layout.fillWidth: true
                    Item {
                        Layout.fillWidth: true; implicitHeight: 10
                        Rectangle { x: parent.width*(Math.min(line.value ?? 0,0)-chart.domain.lo)/chart.domain.span
                            anchors.verticalCenter: parent.verticalCenter
                            width: line.value == null ? 0 : Math.max(1,parent.width*Math.abs(line.value)/chart.domain.span)
                            height: 6; radius: 2; color: chart.seriesColors[line.index] }
                    }
                    Txt { text: chart.valueText(line.value); size: chart.textSize-2; color: Theme.muted }
                    HoverHandler { id: barHover }
                    ToolTip.visible: barHover.hovered
                    ToolTip.text: line.modelData.name + " · " + chart.valueText(line.value)
                }
            }
        }
    }
    Txt { visible: !chart.domain.count; text: "Нет измерений"; color: Theme.muted; size: chart.textSize-1 }
}
