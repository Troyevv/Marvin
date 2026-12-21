import QtQuick
import "mediaWave.js" as Wave

Item {
    id:card
    objectName:"mediaSurface"
    required property var session
    property var hostWindow:null
    property bool closing:false
    readonly property bool active:visible && !!Window.window?.visible && Window.window.visibility!==Window.Minimized
    readonly property bool motion:panel.preferences.animations && panel.preferences.mediaMotion
    readonly property real factor:!motion ? 0 : panel.media.reducedMotion ? .43 : 1
    readonly property bool decor:factor===1
    readonly property color ink:scene.accent
    property bool ready:false
    property bool moving:false
    property real phase:0
    property real energy:0
    property real blend:0
    property real fraction:-1
    property var wake:null
    property var flare:null
    property var pose:null
    property var status:null
    property var pending:null
    property var current:null
    property var anchor:null
    property real correction:0
    property double last:0

    function unit(v){return Math.max(0,Math.min(1,v))}
    function smooth(v){let x=unit(v);return x*x*(3-2*x)}
    function tween(from,to,ms,now){return {from,to,ms:ms*factor,now}}
    function elapsed(t,now){return t.ms ? unit((now-t.now)/t.ms) : 1}
    function mix(a,b,u){return a+(b-a)*u}
    function release(now){
        if(wake && wake.kind!=="release"){
            let from=Wave.wakeAt(wake,now)
            wake=from ? {kind:"release",start:now,duration:238,from} : null
        }
    }
    function redirect(){
        if(!ready || !hostWindow)return
        let now=panel.media.clock()
        pose=tween(hostWindow.exposure,closing?0:1,closing?235:295,now)
        if(closing)release(now)
        tick(now)
    }
    function positionAt(now){
        if(!anchor || !anchor.duration || anchor.point==null)return -1
        if(anchor.validUntil && now>=anchor.validUntil)return -1
        let dt=anchor.playing ? Math.max(0,now-anchor.at) : 0
        return Math.min(anchor.duration,anchor.point+dt*(anchor.rate||1)-correction*(1-smooth(dt/650)))
    }
    function updateSession(initial,allowPulse=true){
        let now=panel.media.clock(), s=session, event=s.reason
        let changed=initial || anchor?.source!==s.source || event==="track" || event==="start"
        // Preserve the monotonic anchor through artwork / title corrections.
        let old=positionAt(now)
        let sameTime=!changed && !event && anchor?.stamp===s.stamp && anchor.position===s.position
                     && anchor.duration===s.duration && anchor.rate===s.rate
        if(!sameTime)syncPosition(s,now,old,changed,event)
        if(changed)wake=null
        if(initial || !motion){
            pending=null
            current=first
            first.snap(s,1)
            second.snap(null,0)
            blend=s.playing?1:0
            status=null
        } else {
            if(changed)swap(s,now)
            else if(pending)pending.content=s
            else current.content=s
            if((status?status.to:blend)!==Number(!!s.playing))
                status=tween(blend,s.playing?1:0,218,now)
        }
        if(!s.playing)release(now)
        else if(allowPulse && decor && positionAt(now)>=0 && (event==="resume" || event==="start" || event==="track")){
            wake=Wave.pulse(event,now,2+203*positionAt(now)/s.duration,Wave.wakeAt(wake,now))
        }
        tick(now,true)
    }
    function syncPosition(s,now,old,changed,event){
        correction=0
        if(!changed && !event && s.playing && old>=0 && s.point!=null){
            let delta=s.point-old
            if(Math.abs(delta)<750)correction=Math.min(150,Math.max(-150,delta))
        }
        anchor=s.source==="example" ? {duration:s.duration,point:s.position,at:now,playing:false} : s
    }
    function insert(slot,content,offset,now){
        pending=null
        if(!slot.matches(content))slot.snap(content,0,offset)
        else slot.content=content
        current=slot
        slot.fade(1,0,300,now)
        let other=slot===first?second:first
        other.fade(0,-offset,261,now)
    }
    function swap(s,now){
        first.sample(now)
        second.sample(now)
        let offset=decor?(s.direction||0)*7:0
        let same=first.matches(s)?first:second.matches(s)?second:null
        let free=first.opacity<second.opacity?first:second
        if(same || free.opacity<.003){
            insert(same||free,s,offset,now)
            return
        }
        if(pending?.slot!==free){
            free.fade(0,free.x,46,now)
            let other=free===first?second:first
            other.fade(1,0,72,now)
        }
        pending={slot:free,content:s,offset}
    }
    function tick(now,immediate=false){
        let dt=last?Math.min(45,now-last):0
        if(pose){
            let t=elapsed(pose,now)
            hostWindow.exposure=mix(pose.from,pose.to,closing?t*t*(2-t):1-(1-t)**3)
            if(t===1){
                pose=null
                if(closing){
                    moving=false
                    hostWindow.finish()
                    return
                }
            }
        }
        first.sample(now)
        second.sample(now)
        if(pending && pending.slot.opacity<=.003)insert(pending.slot,pending.content,pending.offset,now)
        if(status){
            let t=elapsed(status,now)
            blend=mix(status.from,status.to,smooth(t))
            if(t===1)status=null
        }
        let target=session.playing && decor && !closing ? 1 : 0
        energy=decor ? target+(energy-target)*Math.exp(-dt/(target?110:79)) : 0
        if(Math.abs(target-energy)<.014)energy=target
        phase+=dt*.0056*energy
        flare=Wave.wakeAt(wake,now)
        if(!flare)wake=null
        let p=positionAt(now)
        let next=p<0 ? -1 : unit(p/anchor.duration)
        // With motion disabled the path is static. Skip subpixel updates
        // smaller than the prototype's 0.0001 fraction, except on events.
        let redraw=immediate || decor || !last || next<0 || next===1 || Math.abs(next-fraction)>=.0001
        if(redraw && (next!==fraction || (next>=0 && (energy || wake || moving)))){
            fraction=next
            meter.requestPaint()
        }
        moving=!!(pose || status || pending || first.transition || second.transition || wake
                  || target || energy || (anchor.playing && p>=0 && p<anchor.duration))
        last=moving?now:0
    }

    Component.onCompleted:{
        ready=true
        updateSession(true)
        redirect()
    }
    onSessionChanged:if(ready)updateSession(false)
    onClosingChanged:redirect()
    onFactorChanged:if(ready){
        wake=null
        updateSession(true,false)
        redirect()
    }
    FrameAnimation {
        running:card.active && card.moving
        onTriggered:card.tick(panel.media.clock())
    }
    MediaScene {
        id:scene
        anchors.fill:parent
        compact:true
        tones:card.session.tones||{}
        opacity:panel.preferences.mediaOpacity/100
        duration:300*card.factor
    }
    component Pane: Item {
        id:pane
        width:368;height:90
        property var content:null
        property var transition:null
        readonly property real share:opacity/Math.max(.001,first.opacity+second.opacity)
        function matches(s){
            return content && content.source===s.source && content.title===s.title && content.artist===s.artist
        }
        function snap(item,weight,offset=0){
            transition=null
            opacity=weight
            x=offset
            content=item
        }
        function fade(weight,offset,ms,now){
            transition={weight:card.tween(opacity,weight,ms,now),start:x,end:offset}
        }
        function sample(now){
            if(!transition)return
            let w=transition.weight, t=card.elapsed(w,now), e=1-(1-t)**3
            opacity=card.mix(w.from,w.to,e)
            x=card.mix(transition.start,transition.end,e)
            if(t===1){
                if(!w.to)content=null
                transition=null
            }
        }
        MediaCover {
            objectName:"mediaArtwork";x:17;y:10;width:70
            cover:pane.content?.cover||""
            motion:false
        }
        Item {
            x:110;y:14;width:203
            opacity:.12+.88*card.smooth((pane.share-.34)/.32)
            MediaText {
                objectName:"mediaTrackTitle"
                width:parent.width;height:24;px:21;strong:true;font.letterSpacing:.4
                text:pane.content?.title||"Без названия"
                fontSizeMode:Text.Fit;minimumPixelSize:16;maximumLineCount:1
            }
            MediaText {
                y:24;width:parent.width;height:20;px:14
                text:pane.content?.artist||""
                fontSizeMode:Text.Fit;minimumPixelSize:12
            }
        }
    }
    Pane { id:first }
    Pane { id:second }
    Canvas {
        id:meter
        objectName:"mediaWave"
        x:108;y:55;width:207;height:27
        readonly property color accent:card.ink
        onAccentChanged:requestPaint()
        onAvailableChanged:if(available)requestPaint()
        onPaint:Wave.drawMeter(getContext("2d"),card.fraction,card.phase,card.energy,accent,card.flare)
    }
    Item {
        x:312;y:19;width:49;height:61
        Item {
            width:49;height:15;clip:true
            component Label: MediaText {
                width:49;height:15;px:12;font.weight:Font.DemiBold;font.letterSpacing:.1
                horizontalAlignment:Text.AlignHCenter
            }
            Label {
                objectName:"mediaPlayingLabel";text:"Играет"
                // Preserve the reference tint at 92%. Compensate for a white
                // scene behind the card at the lowest background opacity.
                color:Qt.tint(card.ink,Qt.rgba(1,1,1,.31+.20*card.unit((92-panel.preferences.mediaOpacity)/7)))
                opacity:card.smooth((card.blend-.43)/.57)
                y:card.decor?4.5*(1-card.blend):0
            }
            Label {
                objectName:"mediaPausedLabel";text:"Пауза";opacity:card.smooth((.57-card.blend)/.57)
                y:card.decor?-4.5*card.blend:0
            }
        }
        Canvas {
            x:5;y:20;width:39;height:40
            opacity:.16+card.energy*.55+.08*card.blend
            readonly property color ink:card.ink
            onInkChanged:requestPaint()
            onPaint:{
                let c=getContext("2d")
                c.reset()
                let g=c.createRadialGradient(19.5,20,0,19.5,20,19)
                g.addColorStop(0,Qt.alpha(ink,.46))
                g.addColorStop(1,Qt.alpha(ink,0))
                c.fillStyle=g
                c.fillRect(0,0,width,height)
            }
        }
        Repeater {
            model:3
            Item {
                id:bar
                required property int index
                readonly property real glyph:card.decor?card.blend:Number(card.blend>=.5)
                width:4
                height:card.mix(17,[13,19,15][index],glyph)
                       +card.energy*glyph*4.7*Math.sin(card.phase*1.34+index*1.57-.65)
                x:22.4+(index-1)*(5.6+3.3*glyph)
                y:40-height/2
                rotation:card.decor?(index-1)*glyph*7:0
                opacity:index===1?card.blend**1.45:.90+.10*card.blend
                // Cache the small rounded light. Animate the texture, not the shadow.
                Canvas {
                    x:-6;y:-6;width:16;height:30
                    transform:Scale { origin.y:6;yScale:bar.height/18 }
                    readonly property color ink:card.ink
                    onInkChanged:requestPaint()
                    onPaint:{
                        let c=getContext("2d")
                        c.reset()
                        c.beginPath()
                        c.roundedRect(6,6,4,18,2,2)
                        let g=c.createLinearGradient(0,6,0,24)
                        g.addColorStop(0,Qt.tint(ink,"#75ffffff"))
                        g.addColorStop(.53,ink)
                        g.addColorStop(1,Qt.tint(ink,"#4a0b1720"))
                        c.fillStyle=g
                        c.shadowColor=Qt.alpha(ink,.42)
                        c.shadowBlur=6
                        c.fill()
                    }
                }
            }
        }
    }
}
