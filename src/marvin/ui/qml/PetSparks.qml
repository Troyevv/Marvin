import QtQuick

// Pixel accents are timed from the same gesture as the sprite. They stop
// on the last frame and cannot continue after a task or interaction ends.
Canvas {
    id: accents
    required property var actor
    required property bool scenePlaying
    required property bool toLeft
    width: 158; height: 124
    smooth: false
    readonly property string effect: {
        if (!actor.moving || (actor.resident === "koda" && actor.phase === "reaction")) return ""
        if (actor.phase === "reaction")
            return ["tap","returned","back","success"].includes(actor.reaction) ? actor.resident : ""
        if (actor.phase === "sleepBreath") return "sleep"
        if (actor.phase === "travel" && !actor.walker) return "jet"
        if (actor.phase !== "activity") return ""
        // Keep quiet gestures quiet. One accent on a main action is enough.
        if (!actor.clip.endsWith("_beat0") && !actor.job.startsWith("private_")
                && !actor.clip.startsWith("rare_")) return ""
        if (scenePlaying && !["beat","tuning","tea","brew","coffee"].includes(actor.job)) return ""
        return actor.job.replace(/^private_/, "")
    }
    readonly property int tick: effect ? Math.floor(actor.t * (effect === "jet" ? 96 : 32)) : 0
    onTickChanged: requestPaint()
    onEffectChanged: requestPaint()
    onPaint: {
        const c = getContext("2d")
        c.clearRect(0,0,width,height)
        if (!effect || actor.t <= 0 || actor.t >= 1) return
        const u = actor.t
        const mid = width/2
        function dot(x,y,color,w=1,h=1) {
            c.fillStyle = color
            c.fillRect(Math.round(x),Math.round(y),w,h)
        }
        function star(x,y,r,color) {
            r = Math.round(r)
            if (r<1) return
            dot(x-r,y,color,2*r+1)
            dot(x,y-r,color,1,2*r+1)
            dot(x,y,"#fffde0")
        }
        function arc(a) { return Math.sin(Math.max(0,Math.min(1,a))*Math.PI) }
        function glyph(rows,x,y,color) {
            for (let j=0;j<rows.length;j++)
                for (let i=0;i<rows[j].length;i++)
                    if (rows[j][i] !== ".") dot(x+i,y+j,rows[j][i] === "+" ? "#fff2af" : color)
        }
        const amber = "#ffca62", aqua = "#8ff2f0", pink = "#ff8aa5"
        c.globalAlpha = Math.min(1,8*u,8*(1-u))
        if (effect === "jet") {
            const sign = actor.distance < 0 ? 1 : -1
            // The trail builds with deck speed, then dissipates on approach.
            const speed = 16*u*u*(1-u)*(1-u)
            for (let i=0; i<4; ++i) {
                const p = (u*3 + i/4)%1
                c.globalAlpha = speed * arc(p)
                const length = 1 + Math.round(4*speed*(1-p))
                const x = mid + sign*(34 + p*(8 + 14*speed))
                dot(x - length/2, 122 - actor.elevation + i%3*2, i%2 ? amber : aqua, length)
            }
        } else if (actor.phase === "reaction") {
            const p = Math.max(0, Math.min(1, (u-.18)/.77))
            if (p === 0 || p === 1) return
            const hand = toLeft ? -1 : 1
            const x = mid + hand*(42 + 7*Math.sin(p*1.9)) - 4
            const y = 44 - 27*p - 5*arc(p)
            c.globalAlpha = Math.min(1, arc(p)*2.2)
            if (effect === "orbi") {
                star(x+3,y+3,4*arc(p),amber)
                star(x+hand*7,y-7,2*arc(p),aqua)
            } else if (effect === "iva") {
                for (let i=0; i<3; ++i)
                    star(x+hand*i*5,y+6-i*5,3*arc((p-i*.09)*1.3),i%2 ? "#fff2ce" : amber)
            } else if (effect === "nimi") {
                glyph(["...#...","..#.#..",".#...#.","#..+..#",".#...#.","..#.#..","...#..."],x,y,aqua)
                dot(x+hand*8,y+7,aqua,2,2)
            } else if (effect === "sol") {
                glyph(["..++..","#.++.#","##..##",".####.","..##..","..##.."],x,y,"#a4df74")
            } else if (effect === "rin") {
                glyph(["..#####","..#...#","..#...#","..#..##",".##.###","###...."],x,y,"#95cfff")
                star(x+hand*7,y-3,2*arc(p),amber)
            } else if (effect === "sei") {
                glyph(["...#..#","##.#.#.",".#####.","..###.#",".#####.","...#..."],x+3*Math.sin(p*6),y,"#ffa35c")
            } else {
                glyph([".##..##.","#+######","########",".######.","..####..","...##..."],x,y,pink)
            }
        } else if (effect === "sleep") {
            glyph(["####","..#.",".#..","####"],mid+37+6*u,40-18*u,"#afc3ed")
        } else if (effect === "beat" || effect === "tuning" || effect === "headphone") {
            for (let i=0; i<3; ++i) {
                const p = (u-i*.22)/.54
                if (p<=0 || p>=1) continue
                const x = mid+(i%2 ? -1 : 1)*(32+14*p+3*arc(p))
                c.globalAlpha = arc(p)
                glyph(["..###","..#.#","..#..","..#..","###..","##..."],x,68-36*p,i ? aqua : amber)
            }
        } else if (["tea","brew","coffee"].includes(effect)) {
            for (let i=0; i<2; ++i) {
                const p = (u+i*.45)%1
                c.globalAlpha = .6*arc(p)*arc(u)
                for (let h=0; h<8; h++)
                    dot(mid+28+i*4+2*Math.sin(p*7+h*.58),65-p*17-h,"#ffe0b9")
            }
        } else if (["chart","star_pin","radar","radio"].includes(effect)) {
            const nodes = [[31,62],[43,54],[50,37],[59,42]]
            for (let i=0;i<nodes.length;i++) {
                const p = (u-i*.13)*1.85
                const [x,y] = nodes[i]
                if (i && p>0) {
                    const [a,b] = nodes[i-1]
                    for (let j=1; j<=5; j++) dot(mid+a+(x-a)*j/6,b+(y-b)*j/6,"#5788b4")
                }
                star(mid+x,y,3*arc(p),i%2 ? amber : aqua)
            }
        } else if (["garden","seeds","sprout","leaves","pressed_leaf"].includes(effect)) {
            const x=mid-43+6*Math.sin(u*6), y=49-14*arc(u)
            const wings=tick%5<3
            glyph(wings ? ["##...##","###.###",".##+##.",".#...#."] : ["..#.#..","..#+#..","..#.#.."],x,y,amber)
        } else if (["console","data","hologram","calibration"].includes(effect)) {
            for (let i=0;i<3;i++) {
                const p=(u+i/3)%1
                c.globalAlpha=arc(p)*arc(u)
                glyph(["..#..",".#.#.","#...#",".#.#.","..#.."],mid+32+i*5,69-25*p,aqua)
            }
        } else {
            star(mid+30,66,2*arc(u*1.6),amber)
            star(mid+37,55,3*arc((u-.22)*1.5),amber)
            star(mid-36,71,2*arc((u-.44)*1.8),pink)
        }
        c.globalAlpha = 1
    }
}
