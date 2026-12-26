import QtQuick

// A short, silent scene above one desk. Use the same clock as the hands,
// including pauses and profile restoration. No background animation loop.
Canvas {
    id: scene
    objectName: "petMoment"
    required property string resident
    required property string job
    required property string phase
    required property real workMs
    required property real reach
    required property real offset
    required property bool reduced
    required property real progress
    readonly property bool rightShelf: ["mira", "sei", "iva"].includes(resident)
    readonly property real room: Math.min(68, Math.max(0, reach + (rightShelf ? -offset : offset) - 56))
    readonly property real time: Math.max(0, workMs - 750) * .75 % 14700
    readonly property bool playing: job.length > 0 && workMs > 750 && time < 6200 &&
        !["biscuit", "coffee", "book", "pear", "cookie", "bookmark"].includes(job)
    // Move on half ticks. Keep the original rhythm of the pixel drawings
    // (feet, coins, leaves) independent of position along the path.
    readonly property int motionFrame: playing ? Math.floor(time / 25) : -1
    readonly property int tick: Math.floor(motionFrame / 2)
    width: 124; height: 118
    x: 192 + (rightShelf ? reach - width + 28 : -reach - 28)
    visible: playing
    opacity: Math.min(1, time/330, (6200-time)/510,
                      ["tidy","finish","putDown"].includes(phase) ? 1-progress : 1)
    smooth: reduced
    onMotionFrameChanged: requestPaint()
    onRoomChanged: if (playing) requestPaint()
    onResidentChanged: requestPaint()
    onPaint: {
        const c = getContext("2d")
        c.clearRect(0, 0, width, height)
        if (!playing) return
        const u = motionFrame / 248
        const tau = 2 * Math.PI
        function wave(t) { return Math.sin(t * tau) }
        function arch(t) { return Math.sin(Math.PI * Math.max(0, Math.min(1, t))) }
        // Coordinates measured from the shelf towards the resident.
        function px(x, y, color, w=1, h=1) {
            c.fillStyle = color
            c.fillRect((rightShelf ? width-28-w : 28) + Math.round(rightShelf ? -x : x), Math.round(y), w, h)
        }
        function sprite(x, y, rows, colors, flip=false) {
            for (let r=0; r<rows.length; ++r) {
                const row = rows[r]
                for (let col=0; col<row.length; ++col) {
                    const k = row[col]
                    if (k !== ".") px(x + (flip ? row.length-1-col : col), y+r, colors[k])
                }
            }
        }
        const ice = "#9cfcff", gold = "#ffc26b", white = "#fff4d9"
        function star(x, y, color, r=2) {
            px(x-r,y,color,2*r+1)
            px(x,y-r,color,1,2*r+1)
            px(x,y,white)
        }
        function line(x, y, a, b, color) {
            const n = Math.max(1, Math.ceil(Math.max(Math.abs(x-a), Math.abs(y-b))))
            for (let i=0; i<=n; ++i) px(x+(a-x)*i/n, y+(b-y)*i/n, color)
        }

        if (resident === "orbi") {
            // Trace a route one star at a time. A little explorer follows
            // the chart after the telescope has picked up its destination.
            const points = [[-8,65],[8,43],[22,49],[32+room*.22,23],[23+room*.65,32],[17+room,16]]
            const route = Math.min(5, u*7)
            for (let i=0; i<points.length; ++i) {
                if (i>route) break
                const [x,y] = points[i]
                if (i<5) {
                    const [a,b] = points[i+1]
                    for (let j=1; j<=6 && i+j/7<route; ++j)
                        px(x+(a-x)*j/7, y+(b-y)*j/7, "#6587b1")
                }
                star(x,y,i%2 ? ice : gold, i===5 ? 3 : (route-i<.5 ? 2 : 1))
            }
            const x = room * u + 2, y = 71-32*arch(u*.68)-11*u
            sprite(x-8, y, ["..ddrr......","...dbbr.....","..dwwwwwww..",".dbwwiibbbww",
                "..dbbbbbbd..","...drrrd....","..drdd......"],
                {d:"#41406a", b:"#88a5d6", r:"#f47764", w:white, i:ice})
            for (let j=0; j<3; ++j)
                px(x-7-j*3-(tick+j)%3,y+3+j%2,j ? "#ed7940" : gold,j ? 1 : 3)
        } else if (resident === "mira") {
            // Folded paper bird. The near wing folds over the spine on
            // the downstroke, keeping the beak and tail on one flight path.
            const dx = arch(u), x = 1+room*dx, y = 69-42*dx+3*wave(u*4)
            const a = Math.round(9*wave(u*9))
            const flip = u>.5
            const dir = flip ? -1 : 1
            for (let i=0; i<8; ++i) {
                line(x+dir*(3-i),y, x+dir*(-6+i),y-a*(8-i)/9, "#ad86b5")
                line(x+dir*(3-i),y+1, x+dir*(-10+i),y+1-a*(8-i)/7, i<2 ? "#fff3ce" : "#ffd0ac")
            }
            sprite(x-9,y-4,["..............ww..",".............wppgg","www.........wppp..",
                ".wwwwwwwwwwwppp...","....pppppppwpp....","......bbbbbb......","........bb........"],
                {w:white,p:"#ffc19f",g:gold,b:"#b57680"},flip)
            for (let j=0; j<3; ++j) {
                const p=(u*3+j/3)%1
                if (p>.24 && p<.85) star(x-13*dir,y+18*p,p<.52 ? gold : "#995f56",1)
            }
        } else if (resident === "koda") {
            // A tiny platform game over the terminal. The running cat
            // clears each gap and collects a coin at the top of its arc.
            const span = Math.max(30, room+6)
            const run = Math.min(2.999, Math.max(0, (u-.08)*3.65))
            const s = run%1, jump = Math.max(0,Math.min(1,(s-.25)/.72))
            const x = -8+span*run/3, y = 56-8*run-4*jump*(1-jump)*18
            for (let j=0; j<4; ++j) {
                const bx = -8+span*j/3, by = 57-8*j
                px(bx-8,by,"#67deaf",17); px(bx-7,by+1,"#356680",15,2)
                if (j===3) continue
                const cx = bx+span*.2, cy = by-29
                if (run-j<.56) {
                    const w = tick%9<3 ? 1 : 3
                    px(cx-(w-1)/2,cy,"#e88845",w,5); px(cx,cy+1,"#fff293",1,3)
                } else if (run-j<.8) star(cx,cy, gold)
            }
            const c1 = {a:"#e07145", b:"#ffb457", w:white, k:"#462841"}
            const legs = jump>0 && jump<1 ? "..aa......aa.." : tick%6<3 ? "...aa...aa...." : "..aa.....aa..."
            sprite(x-7,y-10,["......b....b..","......bb..bb..","b.....bbbbbb..","bb...abbkbkbb.",
                ".bb..abwwwww..","..abaabbwwbb..","..bbbbbbbab...","..abbbbbbbb...","...aawwwwab...",legs],c1)
        } else if (resident === "iva") {
            // A brass clockwork study. Twelve teeth drive eight in the
            // opposite direction; retain the gear ratio as the pair turns.
            function wheel(x,y,r,teeth,angle,light,dark) {
                for (let j=0; j<teeth; ++j) {
                    const a=angle+j*tau/teeth, dx=Math.cos(a), dy=Math.sin(a)
                    px(x+(r+1)*dx-1,y+(r+1)*dy-1,dark,3,3)
                    px(x+(r+1)*dx-1,y+(r+1)*dy-1,light,2,2)
                    if (j%2===0) line(x,y,x+r*dx,y+r*dy,dark)
                }
                for (let j=0;j<90;j++) {
                    const dx=Math.cos(j*tau/90), dy=Math.sin(j*tau/90)
                    px(x+r*dx,y+r*dy,dark,2,2)
                    px(x+r*dx,y+r*dy,j>46 ? light : dark)
                }
                px(x-2,y-2,dark,5,5); px(x-1,y-1,light,3,3); px(x-1,y-1,white)
            }
            const y = 45+2*wave(u*2)
            wheel(1,y,12,12,u*tau,gold,"#ae6240")
            wheel(20,y-9,8,8,1.52-1.5*u*tau,ice,"#428997")
            if (tick%25<6) star(8, y-14, white,1)
        } else if (resident === "rin") {
            // The speaker meters breathe between notes, with falling peaks.
            const beat = u*(job==="beat" ? 14 : 10)
            for (let j=0; j<15; ++j) {
                const f = beat + .055*j
                const level = (.54 + .23*wave(j/9-beat/4)+.21*wave(j/5+beat/3))
                const h = Math.round(2+level*11*Math.exp(-1.6*(f%1)))
                const x = j*3-21
                for (let k=0;k<h;k++) px(x,68-k*2,k<3 ? "#567cc5" : k<6 ? "#6de8dd" : "#fab96d",2)
                px(x,64-h*2, j%2 ? "#e59aff" : "#f9c2a8",2)
            }
        } else if (resident === "nimi") {
            // Orthographic turntable from the crystal. Draw the far edges
            // first; the brighter near face moves through the projection.
            const vertices=[]
            const y=43+3*wave(u*2)
            for (let i=0;i<4;i++) {
                const a=tau*(u+i/4)
                vertices.push([15*Math.cos(a),y+6*Math.sin(a),Math.sin(a)])
            }
            for (let pass=0;pass<2;pass++) {
                for (let j=0;j<4;j++) {
                    const [x1,y1,z1]=vertices[j], [x2,y2,z2]=vertices[(j+1)%4]
                    const color = pass ? "#75edd9" : "#306783"
                    if ((z1+z2>0)===Boolean(pass))
                        for (const dy of [-10,10]) line(x1,y1+dy,x2,y2+dy,color)
                    if ((z1>0)===Boolean(pass)) line(x1,y1-10,x1,y1+10,color)
                }
            }
            const scan= y+11*wave(u*3)
            px(-17,scan,"#3e94a9",35)
            star(0,y,ice,3)
            for (let j=0; j<5; ++j) px(j*3-6,70-(tick+j*5)%9,"#72bfb8")
        } else if (resident === "sol") {
            const x=4+14*wave(u*1.5)+room*.6*arch(u), y=86-52*arch(u)+4*wave(u*5)
            const w = Math.round(2+7*Math.abs(wave(u*10)))
            for (const d of [-1,1]) {
                for (let j=1; j<=w; ++j) {
                    const a=j/w
                    px(x+d*j,y-a*8,"#753c5e",1,8)
                    px(x+d*j,y-a*8+1,"#ff815e",1,5)
                    px(x+d*j,y-a*8+2,gold,1,2)
                    if (a<.8) px(x+d*j,y+1,"#df6281",1,Math.round(5-3*a))
                    if (a>.85) px(x+d*j,y-a*8+2,white)
                }
                px(x+d,y-4,white)
            }
            px(x,y-3,"#623552",1,8); px(x,y-2,gold,1,3)
        } else if (resident === "sei") {
            // Sakura petals, each with a separate spin and drift speed.
            for (let i=0; i<11; ++i) {
                const p = (u*(1+i%3*.25)+i*.31)%1
                const x = 2+Math.min(room+5,37)*p+(7+i%4)*wave(1.65*p+i*.3)
                const y = 11+92*p
                const sideways = (tick+i*3)%17<6
                px(x,y,"#bf637e",sideways ? 3 : 2,sideways ? 1 : 3)
                if (!sideways) px(x+1,y-1,"#ffabc1",2,3)
                px(x+1,y,"#ffe2cb")
            }
        }
    }
}
