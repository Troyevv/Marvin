import QtQuick

FocusScope {
    id: map
    property var nodes: []
    property string selectedKey: ""
    property string mode: "spatial"
    property real zoom: 1
    property real viewportZoom: zoom
    Behavior on viewportZoom {
        enabled: panel.preferences.animations && map.visible && map.Window.window.visible
        NumberAnimation { duration:350; easing.type:Easing.OutCubic }
    }
    activeFocusOnTab: interactive
    property bool compact: false
    property bool interactive: false
    property bool current: true
    signal nodeSelected(string key)
    signal zoomRequested(real value)
    readonly property int margin: compact ? 18 : 46
    readonly property int leftInset: interactive ? 52 : 0
    readonly property real plotWidth: Math.max(0,width-leftInset)
    Accessible.role: Accessible.Graphic
    Accessible.name: mode === "spatial" ? qsTranslate("FlightRoute", "Route projected from system coordinates") : qsTranslate("FlightRoute", "Route diagram: coordinates unknown")
    Accessible.description: interactive ? qsTranslate("FlightRoute", "Also select a system from the leg list. Use arrows to select and plus or minus to zoom.") : ""
    function point(node) {
        // The EDGPT owner supplies one stable, full-route projection. Only viewport scale is applied here.
        return Qt.point(leftInset+plotWidth/2 + (node.x-.5)*Math.max(1,plotWidth-2*margin)*viewportZoom,
                        height/2 + (.5-node.y)*Math.max(1,height-2*margin)*viewportZoom);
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
    onViewportZoomChanged: repaint()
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
    // Separate the fixed field from the interactive layer. Zoom and selection
    // should redraw route strokes and labels only.
    Canvas {
        id:field
        anchors.fill:parent;anchors.leftMargin:map.leftInset
        visible:map.mode==="spatial" && map.nodes.length>0
        onVisibleChanged:if(visible) requestPaint()
        Connections { target:FlightTheme;function onInkChanged() { if(field.visible) field.requestPaint() } }
        onPaint:{
            const c=getContext("2d"),pw=width,h=height,cx=pw*.53,cy=h*.51,ink=FlightTheme.ink.toString()
            c.reset()
            if (map.mode==="spatial" && pw>0) {
                // The prototype's fixed background texture is independent of
                // telemetry. Only the projected route below has hit targets.
                c.save();c.translate(cx,cy);c.rotate(-.157)
                c.scale(pw/660,h/246)
                c.save();c.scale(1,.31)
                const cloud=c.createRadialGradient(0,0,0,0,0,330)
                cloud.addColorStop(0,Theme.warm?"#51362d":"#285278")
                cloud.addColorStop(.38,"#18335a");cloud.addColorStop(1,"transparent")
                c.fillStyle=cloud;c.fillRect(-330,-330,660,660);c.restore()
                c.strokeStyle=ink;c.lineWidth=.8;c.globalAlpha=.34
                for(let i=1;i<=8;i++) {
                    c.save();c.scale(1,.2585);c.beginPath();c.arc(0,0,i*53,0,Math.PI*2);c.restore();c.stroke()
                }
                c.restore()
                c.strokeStyle=ink;c.lineWidth=.75;c.globalAlpha=.2;c.beginPath()
                for(let i=-9;i<=9;i++) {
                    c.moveTo(cx+i*pw*28/660,h*.2);c.lineTo(cx+i*pw*87/660,h)
                }
                c.stroke()
                let seed=31
                function rand() { seed=(seed*1664525+1013904223)>>>0;return seed/4294967296 }
                const stars=map.compact?220:900,dust=map.compact?300:1400
                for(let i=0;i<stars+dust;i++) {
                    const x=rand(),far=i>=stars
                    const y=far?.5-(x-.5)*.37+(rand()+rand()+rand()-1.5)*.245:rand()
                    const radius=rand()
                    c.globalAlpha=far?.08+rand()*.4:.16+rand()*.6
                    const size=far?.3+radius*1.3:radius<.93?.7+radius:2.6
                    c.fillStyle=far?(i%4?"#8fa3cf":"#fbbb83"):(i%5===0?"#73bcff":i%3===0?"#ffb87a":"#e5e6df")
                    c.fillRect(x*pw,h*y,size,size)
                }
            }
        }
    }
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
            function ring(x,y,r,color,weight) { c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.strokeStyle=color;c.lineWidth=weight;c.stroke() }
            function disc(x,y,r,color) { c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=color;c.fill() }
            function glow(x,y,r,color) {
                const g=c.createRadialGradient(x,y,0,x,y,r)
                g.addColorStop(0,color);g.addColorStop(1,"transparent")
                c.fillStyle=g;c.fillRect(x-r,y-r,2*r,2*r)
            }
            const points=ns.map(n=>map.point(n)), good=FlightTheme.good.toString()
            const alpha=map.current?1:.6
            for(let i=1;i<ns.length;i++) {
                const a=points[i-1],b=points[i],n=ns[i]
                const gap=n.index-ns[i-1].index>1, done=n.state==="visited" || n.current
                const color=done?good:n.next?FlightTheme.paper.toString():ink
                c.beginPath();c.moveTo(a.x,a.y)
                c.quadraticCurveTo((a.x+b.x)/2,(a.y+b.y)/2-(map.compact?5:12),b.x,b.y)
                if(!gap) {
                    c.strokeStyle=done?good:ink
                    for (const weight of [12,7,4]) {
                        c.lineWidth=map.compact?weight*.7:weight;c.globalAlpha=alpha*.14;c.stroke()
                    }
                }
                c.setLineDash(gap?[2,7]:done?[4,4]:n.next?[]:[7,3])
                c.strokeStyle=color;c.lineWidth=map.compact?1.8:2.5;c.globalAlpha=alpha;c.stroke();c.setLineDash([])
            }
            const occupied=[],labels=[]
            for(let i=0;i<ns.length;i++) {
                const n=ns[i],p=points[i],selected=n.key===map.selectedKey,visited=n.state==="visited"
                if(!map.inPlot(p)) continue
                const radius=map.compact?(n.current?9:n.final?8:4):(n.current?16:n.final?14:9)
                const adjacent=[points[i-1],points[i+1]].filter(Boolean)
                const near=Math.min(...adjacent.map(other=>Math.hypot(other.x-p.x,other.y-p.y)))
                const r=Math.max(radius*.68,Math.min(radius,near*.45-(map.compact?3:5)))
                const color=visited?good:n.current?bright:ink
                c.globalAlpha=alpha*.46;glow(p.x,p.y,r*2.6,color);c.globalAlpha=alpha
                disc(p.x,p.y,r,FlightTheme.well.toString())
                ring(p.x,p.y,r,selected?bright:color,selected?2.7:1.3)
                c.globalAlpha=alpha*(n.current||n.final||selected?.78:.3)
                ring(p.x,p.y,r+(map.compact?3:5),color,1)
                c.globalAlpha=alpha
                c.save();c.translate(p.x,p.y)
                const scale=r/radius*(map.compact?.65:1)
                c.scale(scale,scale)
                if(n.current) {
                    const next=points[ns.findIndex(node=>node.next)]
                    if(next) c.rotate(Math.atan2(next.y-p.y,next.x-p.x))
                    c.beginPath();c.moveTo(-8,-5);c.lineTo(13,0);c.lineTo(-8,5);c.lineTo(-4,0);c.closePath()
                    c.fillStyle=FlightTheme.paper.toString();c.fill();c.strokeStyle=ink;c.lineWidth=1;c.stroke()
                } else if(visited) {
                    c.beginPath();c.moveTo(-5,0);c.lineTo(-1,4);c.lineTo(6,-4);c.strokeStyle=good;c.lineWidth=2;c.stroke()
                } else {
                    glow(0,0,n.final?13:7,ink);disc(0,0,n.final?5:2.6,FlightTheme.paper.toString())
                }
                c.restore()
                occupied.push([p.x-r-3,p.y-r-3,p.x+r+3,p.y+r+3])
                if(n.current || n.final || selected || n.next || (!map.compact && ns.length<=10))
                    labels.push({n,p,r,color,rank:n.current?0:selected?1:n.final?2:n.next?3:4})
            }
            // Fit labels around actual anchors, never displace a route point.
            labels.sort((a,b)=>a.rank-b.rank)
            for(const {n,p,r,color} of labels) {
                const size=map.compact?13:15
                c.font="bold "+size+"px '"+Theme.family+"'"
                let name=n.name || qsTranslate("FlightRoute", "Unknown system")
                const max=Math.min(pw*(map.compact?.52:.4),190)
                while(c.measureText(name).width>max && name.length>3) name=name.slice(0,-2)+"…"
                const sub=map.compact?"":n.current?qsTranslate("FlightRoute", "YOU ARE HERE"):n.final?qsTranslate("FlightRoute", "DESTINATION"):n.state==="visited"?qsTranslate("FlightRoute", "TRAVELLED"):n.star_class?qsTranslate("FlightRoute", "CLASS ")+n.star_class:""
                const tw=Math.max(c.measureText(name).width,sub.length*8)+8,th=sub?35:18
                const centered=Math.max(left+2,Math.min(w-tw-2,p.x-tw/2))
                const slots=[[centered,p.y+r+7],[centered,p.y-r-7-th],[p.x+r+8,p.y-th/2],[p.x-r-8-tw,p.y-th/2],
                             [p.x-tw-12,p.y-r-6-th],[p.x-tw-12,p.y+r+6],[p.x+12,p.y+r+6]]
                for(const [x,y] of slots) {
                    if(x<left || x+tw>w || y<0 || y+th>h) continue
                    if(occupied.some(b=>x<b[2] && x+tw>b[0] && y<b[3] && y+th>b[1])) continue
                    occupied.push([x,y,x+tw,y+th])
                    c.textAlign="center";c.lineWidth=3;c.strokeStyle="#040609";c.lineJoin="round"
                    c.strokeText(name,x+tw/2,y+size);c.fillStyle=FlightTheme.paper.toString();c.fillText(name,x+tw/2,y+size)
                    if(sub) {
                        c.font="12px '"+Theme.family+"'"
                        c.strokeText(sub,x+tw/2,y+30);c.fillStyle=color;c.fillText(sub,x+tw/2,y+30)
                    }
                    break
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
