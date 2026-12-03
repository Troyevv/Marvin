import QtQuick

// Three stacked planes trace the request, processing and return path.
Item {
    id: signal
    property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    readonly property bool warm: Theme.warm
    onWarmChanged: drawing.requestPaint()
    property string phase: "idle"
    readonly property bool moving: phase === "active" && Theme.motion(signal, true) > 0
    Accessible.ignored: true
    onPhaseChanged: drawing.requestPaint()
    onInkChanged: drawing.requestPaint()

    Canvas {
        id: drawing
        anchors.fill: parent
        onPaint: {
            const c = getContext("2d")
            c.clearRect(0, 0, width, height)
            c.save()
            const scale = Math.min(width / 300, height / 142)
            c.translate(width / 2, height / 2)
            c.scale(scale, scale)
            const color = signal.ink.toString()
            const quiet = signal.phase === "off"
            function path(points, stroke, fill, alpha, weight) {
                c.beginPath()
                c.moveTo(points[0][0], points[0][1])
                for (let i = 1; i < points.length; ++i) c.lineTo(points[i][0], points[i][1])
                c.globalAlpha = alpha
                if (fill) { c.closePath(); c.fillStyle = fill; c.fill() }
                c.strokeStyle = stroke; c.lineWidth = weight; c.stroke()
            }
            // The rails terminate at a real state marker, never at simulated samples.
            for (let side of [-1, 1]) {
                for (let lane = 0; lane < 3; lane++) {
                    const y = 9 + lane * 10
                    const end = 130 - 9 * lane
                    path([[side*47,y-8],[side*72,y+4],[side*(87+lane*4),y-6],[side*end,y-6]],
                         color, null, quiet ? .15 : .34, 1.1)
                    c.fillStyle = color; c.fillRect(side*end-1.6,y-7.5,3.2,3.2)
                }
            }
            for (let plane = 2; plane >= 0; plane--) {
                const y = -28 + plane * 19
                const alpha = quiet ? .38 : 1 - plane * .19
                const paint = c.createLinearGradient(-61,y-20,61,y+20)
                paint.addColorStop(0, signal.warm ? "#583d29" : "#1e4a4b")
                paint.addColorStop(1, signal.warm ? "#2e2520" : "#152937")
                path([[0,y-25],[60,y+2],[0,y+29],[-60,y+2]],color,paint,alpha,1.8)
                path([[-60,y+2],[0,y+29],[60,y+2],[60,y+7],[0,y+34],[-60,y+7]],color,Theme.bg,.78*alpha,1)
            }
            path([[-24,-27],[-9,-34],[5,-28]],color,null,quiet ? .4 : 1,2.8)
            path([[24,-25],[9,-18],[-5,-24]],color,null,quiet ? .4 : 1,2.8)
            c.restore()
        }
    }
    Rectangle {
        visible: signal.phase === "active"
        x: parent.width / 2 - width / 2
        y: parent.height / 2 - Math.min(parent.width/300, parent.height/142)*26 - height/2
        width: 5; height: width; radius: width/2; color: signal.ink
        SequentialAnimation on opacity {
            running: signal.moving
            loops: Animation.Infinite
            NumberAnimation { from: 1; to: 0.35; duration: 720; easing.type: Easing.InOutSine }
            NumberAnimation { from: 0.35; to: 1; duration: 720; easing.type: Easing.InOutSine }
        }
    }
}
