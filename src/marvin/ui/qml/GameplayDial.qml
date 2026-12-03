import QtQuick
import "."

Item {
    id: dial
    required property var instrument
    required property color ink
    property var current
    readonly property string kind: instrument.kind || ""
    readonly property bool map: kind === "route" && (instrument.nodes || []).length > 1
    implicitWidth: 96; implicitHeight: 72
    Canvas {
        id: glass; anchors.fill: parent; antialiasing: true
        onPaint: {
            const c = getContext("2d"), w = width, h = height, cx = w / 2, cy = h / 2;
            if (w < 1 || h < 1) return;
            c.reset();
            const bright = dial.ink.toString(), dim = Theme.border.toString(), soft = Theme.muted.toString();
            function line(points, color, weight) {
                c.beginPath(); c.strokeStyle = color; c.lineWidth = weight;
                c.moveTo(points[0][0], points[0][1]);
                for (let i=1; i<points.length; i++) c.lineTo(points[i][0], points[i][1]);
                c.stroke();
            }
            function ring(x,y,r,a,b,color,weight) {
                c.beginPath(); c.arc(x,y,r,a,b); c.strokeStyle=color; c.lineWidth=weight; c.stroke();
            }
            function disc(x,y,r,color) {
                c.beginPath(); c.arc(x,y,r,0,Math.PI*2); c.fillStyle=color; c.fill();
            }
            // The navigation instrument plots the local slice of real route stops.
            if (dial.map) {
                for (let x=10; x<w; x+=12) for (let y=8; y<h; y+=12) disc(x,y,.8,dim);
                const nodes=dial.instrument.nodes;
                const point=n=>[12+n.x*(w-24), 12+(1-n.y)*(h-24)];
                for (let i=1; i<nodes.length; i++)
                    line([point(nodes[i-1]),point(nodes[i])], nodes[i].index<=dial.current ? bright : soft,1.7);
                for (const n of nodes) {
                    const [x,y]=point(n);
                    if(n.final) {
                        line([[x,y-6],[x+6,y],[x,y+6],[x-6,y],[x,y-6]],bright,1.8);
                    }
                    if (n.index===dial.current) {
                        ring(x,y,7,0,2*Math.PI,bright,1);
                        disc(x,y,3.8,bright);
                    } else {
                        disc(x,y,3.6,Theme.surface.toString());
                        ring(x,y,3,0,2*Math.PI,n.index<dial.current ? bright : soft,1.4);
                    }
                }
            } else if (dial.kind === "fuel" || dial.kind === "hull") {
                const start=.75*Math.PI, span=1.5*Math.PI, r=Math.min(w,h)*.38;
                ring(cx,cy,r,start,start+span,dim,4);
                ring(cx,cy,r,start,start+span*dial.instrument.ratio,bright,4);
                for (let i=0;i<=10;i++) {
                    const a=start+span*i/10;
                    line([[cx+(r+4)*Math.cos(a),cy+(r+4)*Math.sin(a)],
                          [cx+(r+7)*Math.cos(a),cy+(r+7)*Math.sin(a)]],dim,1);
                }
                const a=start+span*dial.instrument.threshold;
                const dx=Math.cos(a), dy=Math.sin(a);
                const x=cx+(r+2)*dx, y=cy+(r+2)*dy;
                c.beginPath(); c.moveTo(x,y); c.lineTo(x+7*dx-4*dy,y+7*dy+4*dx);
                c.lineTo(x+7*dx+4*dy,y+7*dy-4*dx); c.closePath();
                c.fillStyle=Theme.text.toString(); c.fill();
            } else if (dial.kind === "rank" || dial.kind === "discovery") {
                for (let i=0;i<2;i++) {
                    let y=cy+11+6*i;
                    line([[cx-16,y-7],[cx,y+1],[cx+16,y-7]],i===0?bright:soft,2);
                }
                line([[cx-24,cy+4],[cx-29,cy-4],[cx-29,cy-18]],dim,2);
                line([[cx+24,cy+4],[cx+29,cy-4],[cx+29,cy-18]],dim,2);
            } else if (dial.kind === "stock") {
                for (let i=0;i<3;i++) {
                    const x=cx-22+i*5,y=cy+4+i*4;
                    line([[x-8,y],[x,y+5],[x+5,y+2]],i===2?bright:dim,1.4);
                }
                line([[cx+17,cy+11],[cx+27,cy+5],[cx+27,cy-10]],dim,1.5);
            } else if (dial.kind === "scan") {
                for(let i=0;i<3;i++) ring(cx,cy,20+i*5,-1.1,.9,i===1?bright:dim,1.6);
                for(let i=0;i<3;i++) ring(cx,cy,20+i*5,2.1,3.9,i===1?bright:dim,1.6);
            } else {
                const r=Math.min(w,h)*.33;
                for(let i=0;i<4;i++) {
                    const a=i*Math.PI/2;
                    ring(cx,cy,r,a+.16,a+.85,dim,2);
                    line([[cx+(r-1)*Math.cos(a),cy+(r-1)*Math.sin(a)],[cx+(r+5)*Math.cos(a),cy+(r+5)*Math.sin(a)]],bright,1.6);
                }
            }
        }
        Connections {
            target: dial
            function onInstrumentChanged() { glass.requestPaint() }
            function onInkChanged() { glass.requestPaint() }
            function onCurrentChanged() { glass.requestPaint() }
        }
    }
    Glyph {
        visible: !dial.map; anchors.centerIn: parent
        anchors.verticalCenterOffset: ["rank","discovery"].includes(dial.kind) ? -6 : 0
        width: dial.kind === "stock" ? 33 : 26; height: width
        symbol: dial.instrument.glyph || ""; color: dial.ink
    }
}
