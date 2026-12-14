import QtQuick
import QtQuick.Layouts

Item {
    id:map
    required property var chart
    property bool portrait:false
    property real zoom:1
    property real dx:0
    property real dy:0
    readonly property var selected:chart.selected
    readonly property var nodes:portrait?[]:layout(chart.nodes,width,height)
    readonly property bool warm:FlightTheme.warm
    clip:true
    onNodesChanged:resetView()
    onSelectedChanged:sky.requestPaint()
    onWarmChanged:sky.requestPaint()
    function resetView(){
        zoom=1;dx=0;dy=0;sky.requestPaint()
    }
    function magnify(f,x,y){
        const z=Math.min(5,Math.max(.4,zoom*f))
        dx=x-(x-dx)*z/zoom;dy=y-(y-dy)*z/zoom
        zoom=z;sky.requestPaint()
    }
    function focusBody(body){
        const node=nodes.find(n=>n.body.body_id===body.body_id)
        if(!node)return
        dx=width/2-node.x*zoom;dy=height/2-node.y*zoom;sky.requestPaint()
    }
    // A row per planetary family. Barycentres without a known parent stay separate.
    function layout(list,w,h){
        const roots=list.filter(n=>!n.parent)
        const points=[],positions={}
        const compact=h<280
        let row=0
        function point(n,col,y){
            const p={body:n.body,parent:n.parent,level:n.depth,col:col,row:y}
            positions[n.body.body_id]=p;points.push(p)
        }
        function family(n,col){
            const kids=n.children
            const start=row
            if(!kids.length) row++
            else if(kids.every(k=>!k.children.length)){
                const cols=Math.max(1,Math.min(8,Math.floor((w-60-col*105)/85)))
                for(let i=0;i<kids.length;i++)point(kids[i],col+1+i%cols,row+Math.floor(i/cols))
                row+=Math.ceil(kids.length/cols)
            } else {
                for(const kid of kids)family(kid,col+1)
            }
            point(n,col,(row+start-1)/2)
        }
        for(const root of roots)family(root,0)
        const maxCol=Math.max(1,...points.map(p=>p.col))
        const step=Math.max(compact?70:94,(w-133)/(maxCol+.35))
        const rows=Math.max(compact?34:62,(h-12)/Math.max(row,1))
        for(const p of points){
            p.x=82+(p.col?p.col+.35:0)*step
            p.y=rows*(p.row+.5)-4
            p.r=(p.body.kind==="star"?27:p.body.kind==="moon"?14:19)*(compact ? .60:1)
            p.from=p.parent?positions[p.parent.body.body_id]:null
            p.label=chart.shortName(p.body)
        }
        return points
    }
    function disc(c,x,y,r){
        c.beginPath();c.arc(x,y,r,0,2*Math.PI);c.fill()
    }
    function sphere(c,b,x,y,r){
        const star=b.kind==="star",ice=/ic(y|e)|water/i.test(b.subtype||"")
        const hot=star && (b.temperature_k>0 && b.temperature_k<4500 || /^[MK]( |$)/.test(b.subtype||""))
        const colors=star?(hot?["#ffd08d","#fa7043","#b33216"]:["#fffef0","#ffe7b0","#cd8546"]):
                     ice?["#97d5ed","#427b9c","#051626"]:["#f1d7ac","#90796d","#17171e"]
        if(star){
            const glow=c.createRadialGradient(x,y,r*.8,x,y,r*1.9)
            glow.addColorStop(0,hot?"#cdeb7139":"#b4ffdb92");glow.addColorStop(1,"transparent")
            c.fillStyle=glow;disc(c,x,y,r*1.9)
        }
        c.save()
        const g=c.createRadialGradient(x-r*.39,y-r*.46,0,x-r*.3,y-r*.35,r*1.44)
        g.addColorStop(0,colors[0]);g.addColorStop(.52,colors[1]);g.addColorStop(.93,colors[2]);g.addColorStop(1,"#070e17")
        c.fillStyle=g;disc(c,x,y,r);c.clip()
        c.translate(x,y);c.rotate(ice ? .65:-.14)
        const gas=/giant/i.test(b.subtype||"")
        for(let k=0;k<(gas?24:38);k++){
            c.fillStyle=k%2?"rgba(250,233,195,0.115)":"rgba(2,20,45,0.08)"
            if(gas)c.fillRect(-r,(k/12-1)*r,2*r,(k%3+1)*r/25)
            else disc(c,Math.sin(k*7.9)*r,Math.cos(k*2.83)*r,r*(.05+(k%6)*.037))
        }
        c.restore()
    }
    Canvas {
        id:sky;anchors.fill:parent
        onPaint:{
            const c=getContext("2d"),w=width,h=height
            c.reset()
            const back=c.createRadialGradient(w*.48,h*.56,0,w*.48,h*.56,w*.6)
            back.addColorStop(0,"#142f53");back.addColorStop(1,"#050a12")
            c.fillStyle=back;c.fillRect(0,0,w,h)
            for(let i=0;i<w*h/670;i++){
                c.fillStyle=i%4?"#536679":"#ad9781"
                c.fillRect((i*851.107)%w,(i*39.97+i*i*.2)%h,1.2,1.2)
            }
            if(map.portrait){
                if(map.selected)map.sphere(c,map.selected,h*.51,h*.5,h*.42)
                return
            }
            c.save();c.translate(w*.51,h*.52);c.rotate(-.21);c.scale(1,.26)
            c.lineWidth=2;c.strokeStyle="#203957"
            for(let i=1;i<8;i++){c.beginPath();c.arc(0,0,w*i*.058,0,Math.PI*2);c.stroke()}
            c.restore()
            c.save();c.translate(map.dx,map.dy);c.scale(map.zoom,map.zoom)
            // Cull in world coordinates, leaving room for labels, glows and curved links.
            const left=-map.dx/map.zoom-64,right=(w-map.dx)/map.zoom+64
            const top=-map.dy/map.zoom-64,bottom=(h-map.dy)/map.zoom+64
            c.lineWidth=1.2/map.zoom
            for(const p of map.nodes){
                const f=p.from
                if(!f || p.x<left || f.x>right || (p.y<top && f.y<top) || (p.y>bottom && f.y>bottom))continue
                c.strokeStyle=p.body.body_id===map.selected?.body_id?"#d9e9ff":map.warm?"#986031":"#6483a1"
                c.beginPath();c.moveTo(f.x,f.y)
                const lift=f.y===p.y?-Math.min(h<280?19:32,(p.x-f.x)*.12):0
                c.bezierCurveTo(f.x+58,f.y+lift,p.x-42,p.y+lift,p.x,p.y);c.stroke()
            }
            for(const p of map.nodes){
                if(p.x<left || p.x>right || p.y<top || p.y>bottom)continue
                map.sphere(c,p.body,p.x,p.y,p.r)
                const on=p.body.body_id===map.selected?.body_id
                c.lineWidth=(on?2.7:1)/map.zoom
                c.strokeStyle=on?"#7eedbf":"#607381"
                c.beginPath();c.arc(p.x,p.y,p.r+3,0,Math.PI*2);c.stroke()
                c.textAlign="center";c.font="bold "+(h<280?10:12)+"px sans-serif"
                c.fillStyle=on?"#7eedbf":"#e1edff"
                c.fillText(p.label.length>12?p.label.slice(0,11)+"…":p.label,p.x,p.y+p.r+(h<280?11:14),84)
            }
            c.restore()
        }
    }
    MouseArea {
        anchors.fill:parent;enabled:!map.portrait;objectName:map.portrait?"":"atlasPan"
        property point start
        property point offset
        cursorShape:pressed?Qt.ClosedHandCursor:Qt.OpenHandCursor
        onPressed:m=>{map.forceActiveFocus();start=Qt.point(m.x,m.y);offset=Qt.point(map.dx,map.dy)}
        onPositionChanged:m=>{
            if(pressed){map.dx=offset.x+m.x-start.x;map.dy=offset.y+m.y-start.y;sky.requestPaint()}
        }
        onReleased:m=>{
            if(Math.hypot(m.x-start.x,m.y-start.y)>5)return
            const p=map.nodes.find(n=>Math.hypot((m.x-map.dx)/map.zoom-n.x,(m.y-map.dy)/map.zoom-n.y)<n.r+6)
            if(p)map.chart.choose(p.body,false)
        }
        onWheel:w=>map.magnify(w.angleDelta.y>0?1.16:1/1.16,w.x,w.y)
    }
    activeFocusOnTab:!portrait
    Keys.onPressed:e=>{
        if(e.key===Qt.Key_Home)resetView()
        else if(e.key===Qt.Key_Plus || e.key===Qt.Key_Equal)magnify(1.2,width/2,height/2)
        else if(e.key===Qt.Key_Minus)magnify(1/1.2,width/2,height/2)
        else if(e.key===Qt.Key_Left||e.key===Qt.Key_Up)chart.step(-1)
        else if(e.key===Qt.Key_Right||e.key===Qt.Key_Down)chart.step(1)
        else return
        e.accepted=true
    }
    Column {
        visible:!map.portrait;x:6;y:6;spacing:4
        Repeater {
            model:["+","−","◎"]
            FlightButton {
                required property string modelData
                required property int index
                objectName:map.portrait?"":"atlasZoom"+index
                text:modelData;typeSize:18;implicitWidth:31;implicitHeight:28;leftPadding:1;rightPadding:1
                hint:[qsTranslate("AtlasMap", "Zoom in"),qsTranslate("AtlasMap", "Zoom out"),qsTranslate("AtlasMap", "Reset view · Home")][index]
                onClicked:index===2?map.resetView():map.magnify(index?1/1.25:1.25,map.width/2,map.height/2)
            }
        }
        Txt {text:Math.round(map.zoom*100)+"%";size:11;color:"#d8e9ff"}
    }
}
