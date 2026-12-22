import QtQuick
import "mediaWave.js" as Wave

Canvas {
    id:wave
    objectName:"mediaWave"
    required property MediaPlayback playback
    readonly property color accent:playback.ink
    property real progress:playback.fraction
    property bool preview:false
    readonly property bool drawable:available && visible && playback.active && width>0 && height>0
    function invalidate(){if(drawable)requestPaint()}
    onDrawableChanged:invalidate()
    onProgressChanged:invalidate()
    onPreviewChanged:invalidate()
    onAccentChanged:invalidate()
    Connections {
        target:wave.playback
        function onRepaintWave(){wave.invalidate()}
    }
    onPaint:{
        if(!drawable)return
        // Both pointer input and the lit tip use the full interactive width.
        // The small notification keeps the reference's two pixel inset.
        let compact=playback.compact, page=playback.page
        let amplitude=compact?1:page?Math.min(1.12,.86+width/3000):.96
        let glow=compact?1:page?.74:.88
        Wave.drawMeter(getContext("2d"),progress,playback.phase,playback.energy,accent,
                       preview?null:playback.flare,compact?1:width/203,compact?2:0,
                       height/27,amplitude,glow)
    }
}
