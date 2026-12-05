import QtQuick

FocusScope {
    id: map
    property var nodes: []
    property string selectedKey: ""
    property string mode: "spatial"
    property real zoom: 1
    property bool compact: false
    property bool interactive: false
    property bool current: true
    signal nodeSelected(string key)
    signal zoomRequested(real value)
    readonly property int margin: compact ? 15 : 38
    readonly property int leftInset: interactive ? 52 : 0
    readonly property real plotWidth: Math.max(0,width-leftInset)
    Accessible.role: Accessible.Graphic
    Accessible.name: mode === "spatial" ? "Проекция маршрута по координатам систем" : "Схема маршрута: координаты неизвестны"
    Accessible.description: interactive ? "Выбор системы доступен также в списке этапов справа. Стрелки меняют выбор, плюс и минус меняют масштаб." : ""
    function point(node) {
        // The EDGPT owner supplies one stable, full-route projection. Only viewport scale is applied here.
        return Qt.point(leftInset+plotWidth/2 + (node.x-.5)*Math.max(1,plotWidth-2*margin)*zoom,
                        height/2 + (.5-node.y)*Math.max(1,height-2*margin)*zoom);
    }
    function inPlot(point) {
        return point.x>=leftInset && point.x<=width && point.y>=0 && point.y<=height;
    }
    function repaint() { if (visible && Window.window && Window.window.visible) glass.requestPaint(); }
    function step(direction) {
        if (!nodes.length) return;
        let index=nodes.findIndex(n=>n.key===selectedKey);
        index=Math.max(0,Math.min(nodes.length-1,index+direction));
        nodeSelected(nodes[index].key);
    }
    onNodesChanged: repaint()
    onSelectedKeyChanged: repaint()
    onModeChanged: repaint()
    onZoomChanged: repaint()
    onCompactChanged: repaint()
    onInteractiveChanged: repaint()
    onCurrentChanged: repaint()
    onWidthChanged: repaint()
    onHeightChanged: repaint()
    onVisibleChanged: repaint()
    Keys.onLeftPressed: if (interactive) step(-1)
    Keys.onRightPressed: if (interactive) step(1)
    Keys.onPressed: event => {
        if (!interactive) return;
        if (event.key===Qt.Key_Plus || event.key===Qt.Key_Equal) { zoomRequested(Math.min(3,zoom+.25)); event.accepted=true; }
        else if (event.key===Qt.Key_Minus) { zoomRequested(Math.max(.75,zoom-.25)); event.accepted=true; }
        else if (event.key===Qt.Key_Home) { zoomRequested(1); event.accepted=true; }
    }
    Rectangle { anchors.fill:parent; color:FlightTheme.well }
    Canvas {
        id: glass; anchors.fill:parent; antialiasing:true
        onPaint: {
            const c=getContext("2d"), w=width, h=height, left=map.leftInset, pw=map.plotWidth, ns=map.nodes;
            if(w<1 || h<1) return;
            c.reset();
            // The toolbar owns the left rail. Clip all plotting, including
            // labels and glow, so zoom cannot paint beneath its controls.
            if(map.interactive) { c.save();c.beginPath();c.rect(left,0,pw,h);c.clip(); }
            const ink=FlightTheme.ink.toString(), bright=FlightTheme.bright.toString(), dim=FlightTheme.edge.toString();
            const cx=left+pw*.52,cy=h*.55;
            function line(a,b,color,width) { c.beginPath();c.moveTo(a.x,a.y);c.lineTo(b.x,b.y);c.strokeStyle=color;c.lineWidth=width;c.stroke(); }
            function ring(x,y,r,color,weight) { c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.strokeStyle=color;c.lineWidth=weight;c.stroke(); }
            function disc(x,y,r,color) { c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=color;c.fill(); }
            const halo=c.createRadialGradient(cx,cy,0,cx,cy,pw*.55);
            halo.addColorStop(0,Theme.warm ? "#182b3a" : "#19354a"); halo.addColorStop(1,FlightTheme.well.toString());
            c.fillStyle=halo;c.fillRect(left,0,pw,h);
            c.globalAlpha=.28;c.strokeStyle=dim;c.lineWidth=.7;
            // Perspective datum grid, without fabricated stars or bodies.
            if(map.mode==="spatial") {
                for(let i=1;i<=5;i++) {
                    c.save();c.translate(cx,cy);c.scale(1,.46);c.beginPath();c.arc(0,0,i*pw/8,0,2*Math.PI);c.stroke();c.restore();
                }
                for(let i=0;i<12;i++) {
                    const a=i*Math.PI/6;
                    line(Qt.point(cx,cy),Qt.point(cx+Math.cos(a)*pw*.8,cy+Math.sin(a)*pw*.35),dim,.6);
                }
            } else {
                for(let x=left+20;x<w;x+=32) for(let y=20;y<h;y+=32) disc(x,y,.8,dim);
            }
            c.globalAlpha=map.current?1:.55;
            for(let i=1;i<ns.length;i++) {
                const a=map.point(ns[i-1]),b=map.point(ns[i]);
                const visited=ns[i].state==="visited" || ns[i].current;
                const color=visited ? (Theme.warm ? "#95ccdb" : "#7eacc8") : ink;
                // Subsampling can skip intermediate stops; do not imply a direct jump between them.
                c.setLineDash(ns[i].index-ns[i-1].index>1 ? [2,6] : visited ? [] : [6,4]);
                line(a,b,color,map.compact?1.5:2.3);c.setLineDash([]);
            }
            for(let i=0;i<ns.length;i++) {
                const n=ns[i],p=map.point(n),selected=n.key===map.selectedKey;
                if(!map.inPlot(p)) continue;
                if(n.current || n.final || selected) {
                    const glow=c.createRadialGradient(p.x,p.y,0,p.x,p.y,map.compact?14:24);
                    glow.addColorStop(0,Theme.warm?"rgba(255,157,38,.20)":"rgba(166,212,255,.20)");glow.addColorStop(1,"transparent");
                    c.fillStyle=glow;c.fillRect(p.x-24,p.y-24,48,48);
                }
                const r=map.compact ? 3 : 4.5;
                disc(p.x,p.y,r+1,FlightTheme.well.toString());
                ring(p.x,p.y,r,n.current?bright:ink,n.current?2:1.3);
                if(n.current) {
                    ring(p.x,p.y,r+5,bright,1);
                    disc(p.x,p.y,2.2,bright);
                }
                if(n.final) {
                    const q=r+6;
                    c.beginPath();c.moveTo(p.x,p.y-q);c.lineTo(p.x+q,p.y);c.lineTo(p.x,p.y+q);c.lineTo(p.x-q,p.y);c.closePath();
                    c.strokeStyle=ink;c.lineWidth=1;c.stroke();
                }
                if(selected) ring(p.x,p.y,r+10,bright,1.4);
                const label=!map.compact && (ns.length<=10 || n.current || n.next || n.final || selected);
                if(label) {
                    c.font=(selected || n.current ? "600 " : "")+"13px '"+Theme.family+"'";
                    const max=Math.max(55,Math.min(pw*.34,180));
                    let name=n.name || "Неизвестная система";
                    while(c.measureText(name).width>max && name.length>3) name=name.slice(0,-2)+"…";
                    const tw=c.measureText(name).width;
                    const tx=Math.max(left+8,Math.min(w-tw-8,p.x-tw/2));
                    const ty=p.y>h-45 ? p.y-17 : p.y+27;
                    c.fillStyle=FlightTheme.well.toString();c.fillRect(tx-4,ty-14,tw+8,18);
                    c.fillStyle=selected?bright:FlightTheme.paper.toString();c.fillText(name,tx,ty);
                }
            }
            c.globalAlpha=1;
            if(map.interactive) c.restore();
        }
        Connections { target: FlightTheme; function onInkChanged() { map.repaint() } }
    }
    Rectangle { anchors.fill:parent; color:"transparent"; border.color:FlightTheme.bright; border.width:map.activeFocus?1:0 }
    MouseArea {
        id:routeInput
        anchors.fill:parent;anchors.leftMargin:map.leftInset;enabled:map.interactive;hoverEnabled:true
        cursorShape:Qt.PointingHandCursor
        onClicked: mouse => {
            map.forceActiveFocus();
            const position=map.mapFromItem(routeInput,mouse.x,mouse.y);
            let nearest=null,best=22*22;
            for(const n of map.nodes) {
                const p=map.point(n);
                if(!map.inPlot(p)) continue;
                const d=(p.x-position.x)**2+(p.y-position.y)**2;
                if(d<best) {best=d;nearest=n;}
            }
            if(nearest) map.nodeSelected(nearest.key);
        }
        onWheel: wheel => { map.zoomRequested(Math.max(.75,Math.min(3,map.zoom+(wheel.angleDelta.y>0?.25:-.25)))); wheel.accepted=true; }
    }
    Connections {
        target: map.Window.window
        function onVisibleChanged() { map.repaint() }
    }
}
