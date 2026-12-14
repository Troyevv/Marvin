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
    function swap(){
        previous=current
        current=cover
        front.opacity=1
        if(motion && visible && previous && current) dissolve.restart()
        else previous=""
    }
    onCoverChanged:swap()
    component Picture: Canvas {
        anchors.fill:parent
        property string key:""
        property string url:M.art(key).toString()
        property string loaded:""
        onUrlChanged: {
            if(loaded && loaded!==url) unloadImage(loaded)
            loaded=url
            if(url) loadImage(url)
            requestPaint()
        }
        onImageLoaded:requestPaint()
        onPaint:{
            var ctx=getContext("2d"),r=art.curve
            ctx.reset()
            if(!url || !isImageLoaded(url)) return
            ctx.save();ctx.beginPath();ctx.roundedRect(0,0,width,height,r,r);ctx.clip()
            ctx.drawImage(url,0,0,width,height);ctx.restore()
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
