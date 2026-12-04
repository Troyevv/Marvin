import QtQuick

Item {
    id: viewport
    required property string symbol
    required property string model
    readonly property color phosphor: Theme.warm ? "#f2bf87" : "#8fd2d7"
    Canvas {
        id: glow
        anchors.fill: parent
        property color tone: viewport.phosphor
        onToneChanged: requestPaint()
        onPaint: {
            const c = getContext("2d"); c.reset()
            if (width < 2 || height < 2) return
            const r = Math.min(width,height)*.47
            const g = c.createRadialGradient(width/2,height/2,0,width/2,height/2,r)
            g.addColorStop(0,Qt.rgba(tone.r,tone.g,tone.b,.15))
            g.addColorStop(1,Qt.rgba(tone.r,tone.g,tone.b,0))
            c.fillStyle=g; c.fillRect(0,0,width,height)
            c.strokeStyle=tone.toString(); c.globalAlpha=.28; c.lineWidth=1
            for (let i=0;i<4;i++) {
                const a=i*Math.PI/2
                c.beginPath(); c.arc(width/2,height/2,r,a+.12,a+.48); c.stroke()
            }
        }
    }
    Image {
        anchors.fill: parent
        source: "ships/" + (viewport.symbol || "unknown") + ".svg"
        sourceSize.width: Math.min(1000, Math.max(1, Math.ceil(width*Screen.devicePixelRatio)))
        sourceSize.height: Math.min(1000, Math.max(1, Math.ceil(height*Screen.devicePixelRatio)))
        fillMode: Image.PreserveAspectFit; mipmap: true
        Accessible.role: Accessible.Graphic; Accessible.name: viewport.model
    }
}
