import QtQuick
import "."

Item {
    id:sky
    property string skyArt:""
    component Layer:Canvas {
        property string path
        property string url:path?Qt.resolvedUrl(path).toString():""
        property bool warm:Theme.warm
        onUrlChanged: { if(url)loadImage(url);requestPaint() }
        onWarmChanged:requestPaint()
        onImageLoaded:requestPaint()
        onPaint:{
            let c=getContext("2d")
            c.reset()
            if(!url || !isImageLoaded(url))return
            c.drawImage(url,0,0,width,height)
            if(warm){c.fillStyle="#4cc86113";c.fillRect(0,0,width,height)}
            c.globalCompositeOperation="destination-out"
            for(let axis=0;axis<2;axis++){
                let edge=c.createLinearGradient(0,0,axis?width:0,axis?0:height)
                edge.addColorStop(0,"black")
                edge.addColorStop(.26,"transparent")
                edge.addColorStop(.65,"transparent")
                edge.addColorStop(1,"black")
                c.fillStyle=edge
                c.fillRect(0,0,width,height)
            }
        }
    }
    Layer { width:parent.width;height:parent.height*.69;y:parent.height*.31;path:"media/tide.jpg" }
    Layer { visible:!!sky.skyArt;width:parent.width*.76;x:parent.width*.12;height:parent.height*.61;path:sky.skyArt }
}
