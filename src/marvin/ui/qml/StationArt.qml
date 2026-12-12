import QtQuick

// Schematic silhouette of the observed port class. No map or orbit is inferred.
Canvas {
    id:art
    property string kind:""
    property bool sky:false
    onKindChanged:requestPaint()
    onWidthChanged:requestPaint()
    onHeightChanged:requestPaint()
    onVisibleChanged:if(visible)requestPaint()
    onPaint:{
        if (!available || !width || !height) return
        let c=getContext("2d")
        c.reset()
        if(sky){
            const g=c.createLinearGradient(0,0,width,height)
            g.addColorStop(0,"#08111e");g.addColorStop(.6,"#0e2034");g.addColorStop(1,"#080e17")
            c.fillStyle=g;c.fillRect(0,0,width,height)
            for(let i=0;i<140;i++){
                c.fillStyle=i%3?"#44637b":"#829bb3"
                c.fillRect(((i*337+17)*i%1789)/1789*width,((i+61)*179%397)/397*height,1+i%2*.5,1)
            }
        }
        const scale=Math.min(width/250,height/155)
        c.translate(width/2,height/2);c.scale(scale,scale);c.rotate(-.33)
        function polygon(points,fill,edge){
            c.beginPath()
            points.forEach((p,i)=>i?c.lineTo(p[0],p[1]):c.moveTo(p[0],p[1]))
            c.closePath();c.fillStyle=fill;c.fill();c.strokeStyle=edge;c.lineWidth=1.4;c.stroke()
        }
        function ring(x,y,r,w,ink){
            c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.strokeStyle=ink;c.lineWidth=w;c.stroke()
        }
        if (sky) {
            c.save();c.translate(0,36);c.scale(1.25,.22);ring(0,0,98,5,"#362f2c");ring(0,0,102,1,"#946f43");c.restore()
        }
        if(kind==="Coriolis" || kind==="Dodec" || kind==="AsteroidBase"){
            for(let i=0;i<8;i++){
                c.save();c.scale(1,.8);c.rotate(i*Math.PI/4)
                polygon([[0,0],[71,-30],[71,30]],["#405569","#637888","#203646","#86999e"][i%4],"#293e4e")
                c.restore()
            }
            c.scale(1,.78);ring(0,0,45,12,"#213342");ring(0,0,42,2,"#8ca4b5");ring(0,0,30,5,"#355163")
            polygon([[-22,-6],[22,-6],[22,6],[-22,6]],"#081724","#a0c1bc")
        } else if(kind==="Orbis" || kind==="Ocellus"){
            c.save();c.scale(1,.56)
            for(let i=0;i<8;i++){
                c.rotate(Math.PI/4);c.fillStyle="#687e8d";c.fillRect(0,-2,70,4)
            }
            ring(0,0,70,16,"#172735");ring(0,0,76,1.6,"#acc3c9");ring(0,0,65,1.8,"#849ba5")
            for(let i=0;i<28;i++){c.rotate(Math.PI/14);c.fillStyle=i%4?"#8b9e9a":"#506570";c.fillRect(67,-7,7,14)}
            c.restore()
            polygon([[-8,-8],[12,-14],[67,-12],[80,0],[71,12],[1,11]],"#263949","#aec3cb")
            polygon([[2,-8],[65,-10],[77,-1],[8,2]],"#607a8b","#899fa9")
            ring(0,0,12,4,"#82999c");ring(0,0,6,8,"#0a222e")
        } else {
            for(let i=0;i<5;i++){
                c.save();c.translate(32*(i-2),i%2?-8:12)
                c.fillStyle="#4d677b";c.fillRect(-15,-19,33,56);c.strokeStyle="#8ca4af";c.strokeRect(-15,-19,33,56)
                c.fillStyle="#1d3142";c.fillRect(-11,-10,24,28);c.fillStyle="#f4bb6e";c.fillRect(-8,-6,10,2)
                c.restore()
            }
        }
    }
}
