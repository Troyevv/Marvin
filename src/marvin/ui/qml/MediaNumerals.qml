import QtQuick
import "."

Canvas {
    id:digits
    property string year
    property bool warm:Theme.warm
    onWarmChanged:requestPaint()
    onYearChanged:requestPaint()
    onPaint:{
        var c=getContext("2d")
        c.reset()
        c.save()
        c.font="italic bold 380px '"+Theme.family+"'"
        c.textBaseline="alphabetic"
        var w=c.measureText(year).width
        c.scale(width*.92/Math.max(1,w),height/365)
        var g=c.createLinearGradient(0,0,45,height)
        g.addColorStop(0,"#bde6fc")
        g.addColorStop(.24,warm?"#677884":"#2d637b")
        g.addColorStop(.50,warm?"#bd7940":"#30526a")
        g.addColorStop(.67,"#fdab6b")
        g.addColorStop(.79,warm?"#5b3325":"#264351")
        g.addColorStop(1,"#122732")
        c.fillStyle=g
        c.globalAlpha=.79
        c.fillText(year,15,304)
        c.lineWidth=1.6
        c.strokeStyle=warm?"#ffcd85":"#b3edff"
        c.strokeText(year,15,304)
        c.restore()
    }
}
