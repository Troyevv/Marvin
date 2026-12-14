import QtQuick
import "media.js" as M
import "."

Item {
    id:art
    property string cover:""
    property real curve:width*.09
    property bool motion:panel.preferences.mediaMotion && panel.preferences.animations
    property string current:""
    property string previous:""
    height:width
    onMotionChanged:if(!motion && dissolve.running) {dissolve.stop();front.opacity=1;previous=""}
    function swap(){
        dissolve.stop()
        previous=current
        current=cover
        front.opacity=1
        if(motion && visible && previous && current) dissolve.restart()
        else previous=""
    }
    onCoverChanged:swap()
    component Picture: Canvas {
        anchors.fill:parent
        id:picture
        objectName:"mediaPicture"
        property string paintedKey:""
        onAvailableChanged:if(available)requestPaint()
        property string key:""
        property string url:M.art(key).toString()
        property string loaded:""
        onUrlChanged:{
            if(loaded && loaded!==url)unloadImage(loaded)
            loaded=""
            if(url && (!url.startsWith("image://media/") || panel.media.prepareCover(key))) display()
            requestPaint()
        }
        function display(){
            loaded=url
            loadImage(url)
            requestPaint()
        }
        Connections {
            target:panel.media
            function onCoverReady(digest){if(digest===picture.key)picture.display()}
        }
        onImageLoaded:requestPaint()
        onPaint:{
            var ctx=getContext("2d"),r=art.curve
            ctx.reset()
            if(!loaded || !isImageLoaded(loaded)) return
            ctx.save();ctx.beginPath();ctx.roundedRect(0,0,width,height,r,r);ctx.clip()
            var img={width:(key==="elite"||key==="forza")?210:1,height:(key==="elite"||key==="forza")?79:1}
            if(img.width>1){
                let zoom=Math.max(width/img.width,height/img.height)
                ctx.drawImage(loaded,(width-img.width*zoom)/2,(height-img.height*zoom)/2,img.width*zoom,img.height*zoom)
            } else ctx.drawImage(loaded,0,0,width,height)
            ctx.restore()
            paintedKey=key
        }
    }
    Rectangle {
        anchors.fill:parent;radius:art.curve;color:Theme.warm?"#432b1a":"#133044"
        Glyph { anchors.centerIn:parent;width:parent.width*.45;height:width;symbol:"media";color:Theme.blue }
    }
    Picture { key:art.previous }
    Picture { id:front;key:art.current }
    Rectangle { anchors.fill:parent;radius:art.curve;color:"transparent";border.color:"#30ffffff" }
    NumberAnimation { id:dissolve;target:front;property:"opacity";from:0;to:1;duration:320;easing.type:Easing.InOutSine;onFinished:art.previous="" }
}
