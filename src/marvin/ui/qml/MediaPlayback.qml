import QtQuick
import "mediaWave.js" as Wave

Item {
    id:card
    objectName:"mediaSurface"
    required property var session
    required property rect artRect
    required property rect textRect
    required property Component titles
    property bool compact:false
    property bool page:false
    signal repaintWave()
    property real point:-1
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
        if(!anchor || anchor.point==null)return -1
        if(anchor.validUntil && now>=anchor.validUntil)return -1
        let dt=anchor.playing && anchor.stamp ? Math.max(0,now-anchor.at) : 0
        return Math.min(anchor.duration||Infinity,anchor.point+dt*(anchor.rate||1)-correction*(1-smooth(dt/650)))
    }
    function updateSession(initial,allowPulse=true){
        let now=panel.media.clock(), s=session, event=initial && !compact ? "" : s.reason
        if(!compact){
            // Preserve the interactive player's timeline even if artwork or
            // mixer updates arrive without a fresh timeline stamp.
            let dt=s.playing && s.stamp ? Math.max(0,Date.now()-s.stamp)*(s.rate||1) : 0
            s=Object.assign({},s,{at:now,point:s.position==null?null:s.position+dt})
        }
        let changed=initial || anchor?.source!==s.source || event==="track" || event==="start"
        // Preserve the monotonic anchor through artwork / title corrections.
        let old=positionAt(now)
        let sameTime=!changed && !event && anchor?.stamp===s.stamp && anchor.position===s.position
                     && anchor.duration===s.duration && anchor.rate===s.rate && anchor.playing===s.playing
        if(!sameTime)syncPosition(s,now,old,changed,event)
        if(changed)wake=null
        if(initial || !motion || !s.source || !current?.content?.source){
            pending=null
            current=first
            first.snap(s,1)
            second.snap(null,0)
            blend=s.playing?1:0
            status=null
        } else {
            // Titles can lead the timeline. Crossfade them in place without
            // opening a window or restarting the notification deadline.
            if(changed || (!pending && !current.matches(s)))swap(s,now)
            else if(pending)pending.content=s
            else current.content=s
            if((status?status.to:blend)!==Number(!!s.playing))
                status=tween(blend,s.playing?1:0,218,now)
        }
        if(!s.playing)release(now)
        else if(allowPulse && decor && s.duration>0 && positionAt(now)>=0 && (event==="resume" || event==="start" || event==="track")){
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
        let offset=decor?(s.direction||0)*(compact?7:12):0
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
        let p=positionAt(now)
        let valid=p>=0 && anchor.duration>0
        let target=session.playing && decor && !closing && (compact || valid) ? 1 : 0
        energy=decor ? target+(energy-target)*Math.exp(-dt/(target?110:79)) : 0
        if(Math.abs(target-energy)<.014)energy=target
        phase+=dt*.0056*energy
        flare=Wave.wakeAt(wake,now)
        if(!flare)wake=null
        let next=valid ? unit(p/anchor.duration) : -1
        if(!compact && (immediate || Math.floor(p/1000)!==Math.floor(point/1000)))point=p
        // With motion disabled the path is static. Skip subpixel updates
        // smaller than the prototype's 0.0001 fraction, except on events.
        let redraw=immediate || decor || !last || next<0 || next===1 || Math.abs(next-fraction)>=.0001
        if(redraw && (next!==fraction || (next>=0 && (energy || wake || moving)))){
            fraction=next
            repaintWave()
        }
        moving=!!(pose || status || pending || first.transition || second.transition || wake
                  || target || energy || (anchor.playing && p>=0 && p<(anchor.duration||Infinity) && !!anchor.stamp))
        last=moving?now:0
    }

    Component.onCompleted:{
        ready=true
        updateSession(true)
        redirect()
    }
    onSessionChanged:if(ready)updateSession(!active && !compact,active)
    onActiveChanged:if(ready && active && !compact)updateSession(true,false)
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
        compact:card.compact;player:!card.page && !card.compact
        tones:card.session.tones||{}
        opacity:card.page?1:panel.preferences.mediaOpacity/100
        duration:300*card.factor
    }
    component Pane: Item {
        id:pane
        width:card.width;height:card.height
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
            objectName:"mediaArtwork"
            visible:!!pane.content?.source
            x:card.artRect.x;y:card.artRect.y;width:card.artRect.width
            cover:pane.content?.cover||""
            motion:card.motion && card.active && !pane.transition && pane.opacity===1
            duration:300*card.factor
        }
        Loader {
            x:card.textRect.x;y:card.textRect.y;width:card.textRect.width;height:card.textRect.height
            active:!!pane.content?.source
            readonly property var trackData:pane.content||{}
            opacity:.12+.88*card.smooth((pane.share-.34)/.32)
            sourceComponent:card.titles
        }
    }
    Pane { id:first }
    Pane { id:second }
}
