import QtQuick
import "."

Item {
    id: scene
    property var tones: ({})
    property bool compact:false
    property bool player:false
    property bool story:false
    property bool quiet:false
    property bool motion: panel.preferences.animations && panel.preferences.mediaMotion
    property int duration:320
    property int mode:panel.preferences.mediaPalette
    readonly property bool warm:Theme.warm
    readonly property bool adaptive:mode !== 1 && !!tones?.base
    property color accent:mode === 0 && adaptive ? tones.accent : warm ? "#ffb65c" : "#8ddcff"
    readonly property color base:adaptive ? tones.base : warm ? "#25170f" : "#082437"
    readonly property color glow:adaptive ? tones.glow : warm ? "#cc6d29" : "#2089bd"
    readonly property color light:adaptive ? tones.light : warm ? "#ffc679" : "#89e8ff"
    readonly property string signature:[base,glow,light,warm,story,compact,player].join("/")
    property bool ready:false
    Behavior on accent { ColorAnimation { duration:scene.motion?scene.duration:0;easing.type:scene.compact?Easing.BezierSpline:Easing.Linear;easing.bezierCurve:[1/3,0,2/3,1,1,1] } }
    onMotionChanged: if(ready && !motion && fade.running) {
        fade.stop();upper.opacity=0;lower.colors=colors()
    }
    onSignatureChanged: if(ready) change.restart()
    Component.onCompleted: { ready=true; lower.colors=colors();lower.requestPaint() }
    function colors(){return {base:base,glow:glow,light:light,warm:warm}}
    Timer {
        id:change; interval:0
        onTriggered: {
            if(fade.running) {
                fade.stop()
                let amount=upper.opacity
                function blend(a,b){return Qt.rgba(a.r+(b.r-a.r)*amount,a.g+(b.g-a.g)*amount,a.b+(b.b-a.b)*amount,1)}
                lower.colors={base:blend(lower.colors.base,upper.colors.base),glow:blend(lower.colors.glow,upper.colors.glow),
                    light:blend(lower.colors.light,upper.colors.light),warm:scene.warm}
            }
            upper.opacity=0
            if(!scene.motion || !scene.visible) lower.colors=scene.colors()
            else { upper.colors=scene.colors();fade.restart() }
        }
    }
    NumberAnimation {
        id:fade; target:upper;property:"opacity";from:0;to:1;duration:scene.duration;easing.type:scene.compact?Easing.BezierSpline:Easing.InOutSine
        easing.bezierCurve:[1/3,0,2/3,1,1,1]
        onFinished:{lower.colors=upper.colors;upper.opacity=0}
    }
    function contour(c,w,h,overlay){
        c.beginPath()
        if(overlay){
            c.moveTo(.10*w,.02*h)
            c.bezierCurveTo(.36*w,.04*h,.53*w,.102*h,.86*w,.037*h)
            c.bezierCurveTo(1.045*w,-.016*h,.965*w,.28*h,.983*w,.62*h)
            c.bezierCurveTo(.987*w,1.046*h,.93*w,.943*h,.74*w,.954*h)
            c.bezierCurveTo(.47*w,.927*h,.42*w,.94*h,.116*w,.984*h)
            c.bezierCurveTo(-.022*w,1.02*h,.014*w,.69*h,.012*w,.36*h)
            c.bezierCurveTo(.012*w,.075*h,.04*w,.005*h,.10*w,.02*h)
        } else c.roundedRect(2,2,w-4,h-4,w*.046,w*.046)
        c.closePath()
    }
    component Field: MediaCanvas {
        property var colors:null
        onColorsChanged:requestPaint()
        onPaint:{
            if(!colors)return
            var c=getContext("2d"), w=width,h=height,a=colors, tiny=scene.compact, overlay=tiny||scene.player
            c.reset()
            c.save()
            scene.contour(c,w,h,overlay)
            c.clip()
            c.fillStyle=a.warm?"#130e0c":"#04111c";c.fillRect(0,0,w,h)
            c.fillStyle=Qt.alpha(a.base,a.warm?.4:.72);c.fillRect(0,0,w,h)
            function mist(x,y,r,color,strength){
                var g=c.createRadialGradient(x*w,y*h,0,x*w,y*h,r*w)
                g.addColorStop(0,Qt.alpha(color,strength));g.addColorStop(1,Qt.alpha(color,0))
                c.fillStyle=g;c.fillRect(0,0,w,h)
            }
            mist(0,0,.24,a.warm?"#ff9453":a.glow,scene.quiet?.08:.53)
            mist(.37,.23,.265,a.light,scene.quiet?.05:.38)
            mist(.95,.83,.4,a.glow,scene.quiet?.04:.22)
            mist(.49,1.14,.28,a.light,.18)
            if(!scene.quiet && !scene.story){
                mist(.37,.15,.13,a.light,.23)
                mist(.32,.44,.17,a.glow,.24)
                mist(.76,.11,.21,a.glow,.17)
                mist(.46,.79,.27,"#020a10",.23)
            }
            if(overlay || scene.story){
                for(var i=0;i<76;i++){
                    var t=i/76, mid=scene.story?.72:.38
                    c.beginPath()
                    if(overlay){
                        let bend=.035*Math.sin(i*2.35)
                        c.moveTo(w*.62,h*(.12+t*.51))
                        c.bezierCurveTo(w*.76,h*(.5-.3*t+bend),w*.91,h*(.14+.43*t+bend),w*1.02,h*(.53-.48*t))
                    } else {
                        c.moveTo(w*.25,h*(mid+t*.37))
                        c.bezierCurveTo(w*.65,h*(mid-.78*t),w*.73,h*(mid+.41*t),w*1.04,h*(mid-.37*t))
                    }
                    c.strokeStyle=Qt.alpha(overlay?a.glow:a.light,.022+.107*Math.pow(Math.sin(i*1.8),6))
                    c.lineWidth=.35+(i%7)*.12;c.stroke()
                }
                mist(.9,.15,.21,a.glow,.16)
            }
            if(scene.story) {
                mist(.54,.42,.49,a.warm?"#e57029":"#f0894c",.27)
                mist(.2,.6,.35,a.glow,.32)
            }
            mist(.73,.38,.38,"#04080c",.48)
            // Keep the reflected light on the rim and underneath the artwork.
            // At 85% opacity the game behind the labels can be pure white.
            if(!overlay && !scene.story && !scene.quiet) {
                // Keep the halo behind the artwork as metadata moves left.
                let veil=c.createLinearGradient(0,0,w,0)
                veil.addColorStop(0,"transparent")
                veil.addColorStop(.24,"transparent")
                veil.addColorStop(.34,"#42040810")
                veil.addColorStop(.60,"transparent")
                c.fillStyle=veil;c.fillRect(0,0,w,h)
            }
            if(overlay) {
                let shade=c.createLinearGradient(0,0,w,0)
                shade.addColorStop(tiny?.22:.38,"transparent")
                shade.addColorStop(tiny?.29:.425,"#88010b12")
                shade.addColorStop(.58,"#48010a10")
                shade.addColorStop(.96,"#12030912")
                shade.addColorStop(1,"transparent")
                c.fillStyle=shade
                c.fillRect(0,0,w,h)
            }
            c.restore()
            scene.contour(c,w,h,overlay)
            var edge=c.createLinearGradient(0,0,w,h)
            edge.addColorStop(0,a.warm?"#ffe6b7":"#bcf6ff")
            edge.addColorStop(.28,Qt.alpha(a.glow,.42))
            edge.addColorStop(.70,Qt.alpha(a.glow,.24))
            edge.addColorStop(1,Qt.alpha(a.warm?"#ff8033":a.glow,.55))
            c.strokeStyle=edge;c.lineWidth=tiny?1.2:1.75;c.stroke()
        }
    }
    Field { id:lower }
    Field { id:upper;opacity:0 }
    MediaCanvas {
        // Original seeded grain, precomputed by tests/media_grain.py.
        // Resizing changes the clip, never the texture request.
        readonly property string texture:Qt.resolvedUrl("media/grain-"+(scene.compact?"toast":scene.player?"player":"page")+".png").toString()
        onTextureChanged:loadImage(texture)
        onImageLoaded:requestPaint()
        onPaint:{
            let c=getContext("2d")
            c.reset()
            if(!texture || !isImageLoaded(texture))return
            c.save()
            scene.contour(c,width,height,scene.compact || scene.player)
            c.clip()
            c.drawImage(texture,0,0,width,height)
            c.restore()
        }
    }
}
