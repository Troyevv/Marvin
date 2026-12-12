import QtQuick

Item {
    id: frame
    property real cut: 12
    property color ink: FlightTheme.ink
    property color fill: FlightTheme.surface
    property color edge: FlightTheme.edge
    property bool arrow: false
    property bool prominent: false
    property bool selected: false
    property bool focused: false
    property bool lit: false
    function repaint() { if (visible && width > 0 && height > 0) rim.requestPaint(); }
    Component.onCompleted: Qt.callLater(repaint)
    // A delegate may be created during layout, before Canvas has a context.
    // Coalesce the final resolved size and visibility on the next Qt turn.
    onWidthChanged: Qt.callLater(repaint)
    onHeightChanged: Qt.callLater(repaint)
    onVisibleChanged: if (visible) Qt.callLater(repaint)
    onInkChanged: repaint()
    onFillChanged: repaint()
    onEdgeChanged: repaint()
    onSelectedChanged: repaint()
    onFocusedChanged: repaint()
    onLitChanged: repaint()
    onProminentChanged: repaint()
    onCutChanged: repaint()
    Canvas {
        id: rim
        anchors.fill: parent
        antialiasing: true
        onAvailableChanged: if (available) frame.repaint()
        onVisibleChanged: if (visible) frame.repaint()
        onPaint: {
            const c = getContext("2d"), w = width, h = height, k = Math.min(frame.cut, w / 4, h / 3);
            if (w < 1 || h < 1) return;
            c.reset();
            function outline(inset) {
                if (frame.arrow) {
                    const d = w * .04
                    c.beginPath(); c.moveTo(d,inset); c.lineTo(w-d,inset); c.lineTo(w-inset,h/2)
                    c.lineTo(w-d,h-inset); c.lineTo(d,h-inset); c.lineTo(inset,h/2); c.closePath()
                    return
                }
                c.beginPath(); c.moveTo(k, inset); c.lineTo(w-k, inset);
                c.lineTo(w-inset, k); c.lineTo(w-inset, h-k); c.lineTo(w-k, h-inset);
                c.lineTo(k, h-inset); c.lineTo(inset, h-k); c.lineTo(inset, k); c.closePath();
            }
            outline(1);
            const warm = Theme.warm, hot = FlightTheme.bright.toString()
            const amber = frame.ink.toString(), edge = frame.edge.toString()
            const g = c.createLinearGradient(0, 0, frame.selected ? 0 : w, frame.arrow ? 0 : h)
            if (frame.arrow) {
                g.addColorStop(0, warm ? "#71350f" : "#1c5269")
                g.addColorStop(.5, warm ? "#211007" : "#0a1926")
                g.addColorStop(1, warm ? "#592705" : "#133758")
            } else if (frame.selected) {
                g.addColorStop(0, warm ? "#b9580d" : "#216087")
                g.addColorStop(1, warm ? "#431b04" : "#112b48")
            } else {
                g.addColorStop(0, warm ? "#301509" : "#162c40")
                g.addColorStop(.55, frame.fill === FlightTheme.well ? frame.fill.toString() : warm ? "#08090c" : "#060f18")
                g.addColorStop(1, warm ? "#1f1008" : "#0d2130")
            }
            c.globalAlpha = frame.prominent ? .94 : .97
            c.fillStyle = g; c.fill(); c.globalAlpha = 1
            if (frame.lit) { c.globalAlpha=.16; c.fillStyle=amber; c.fill(); c.globalAlpha=1 }
            const bevel=c.createLinearGradient(0,0,w,h)
            for (const [stop,color] of [[0,hot],[.035,amber],[.13,edge],[.31,amber],[.51,edge],[.8,edge],[.965,amber],[1,hot]])
                bevel.addColorStop(stop,color)
            const strong = frame.prominent || frame.arrow || frame.selected || frame.focused
            if (strong || frame.lit) {
                c.strokeStyle=amber
                for (const weight of [16,8,4]) {
                    c.lineWidth=weight; c.globalAlpha=frame.selected?.14:.05; c.stroke()
                }
                c.globalAlpha=1
            }
            c.strokeStyle = frame.focused || frame.selected ? hot : bevel
            c.lineWidth = strong ? 2 : 1
            c.stroke()
            if (frame.prominent || (h>68 && !frame.arrow)) {
                outline(frame.prominent?5:3)
                c.strokeStyle=bevel; c.globalAlpha=frame.prominent?.54:.27; c.lineWidth=1; c.stroke()
                c.globalAlpha=1
                for (let side=0;side<2;side++) {
                    c.save()
                    if (side) { c.translate(w,h); c.rotate(Math.PI) }
                    const end=Math.min(w*.32,240)
                    c.beginPath();c.moveTo(2,k+Math.min(h*.18,60));c.lineTo(2,k);c.lineTo(k,2);c.lineTo(end,2)
                    const flare=c.createLinearGradient(0,0,end,0)
                    flare.addColorStop(0,amber);flare.addColorStop(.26,hot);flare.addColorStop(1,"transparent")
                    c.strokeStyle=flare;c.lineWidth=frame.prominent?2:1;c.stroke()
                    c.restore()
                }
            }
            if (frame.selected) {
                c.beginPath(); c.moveTo(k+4,h-3); c.lineTo(w-k-4,h-3);
                c.strokeStyle=frame.ink.toString(); c.lineWidth=2; c.stroke();
            }
        }
    }
}
