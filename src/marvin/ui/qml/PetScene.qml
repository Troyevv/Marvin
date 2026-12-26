import QtQuick

Item {
    id: scene
    required property string resident
    required property bool warm
    required property real stride
    required property bool reduced
    required property bool active
    required property int stations
    required property string themePath
    required property string centerProp
    readonly property color trim: warm ? "#a66b40" : "#476989"
    readonly property color base: warm ? "#523625" : "#243951"
    readonly property color light: warm ? "#ffcd76" : "#74dfff"
    readonly property int reach: stride+55
    readonly property int middle: Math.floor(stations/3)%3 - 1
    readonly property var shelves: ({
        orbi:[[23,28,287,285,45],[342,27,261,288,37]],
        mira:[[640,7,268,306,39],[954,15,286,300,42]],
        koda:[[10,347,287,276,44],[321,398,284,220,43]],
        rin:[[633,371,301,245,45],[948,346,298,275,44]],
        sei:[[25,641,278,285,39],[319,625,300,299,42]],
        nimi:[[664,634,235,291,32],[942,668,312,242,46]],
        iva:[[12,955,283,299,42],[320,943,295,307,42]],
        sol:[[627,944,296,305,43],[926,975,328,270,46]]
    })[resident]

    // Pool of light on the back of the shelf, behind the silhouette.
    // Redraw only on a resident, layout or palette change.
    Canvas {
        anchors.fill: parent
        smooth: false
        property int span: scene.reach
        property string key: scene.resident
        property bool amber: scene.warm
        onSpanChanged: requestPaint()
        onKeyChanged: requestPaint()
        onAmberChanged: requestPaint()
        onPaint: {
            const c = getContext("2d")
            c.clearRect(0,0,width,height)
            function glow(x,y,r,color) {
                const g = c.createRadialGradient(x,y,0,x,y,r)
                g.addColorStop(0,color)
                g.addColorStop(1,"rgba(0,0,0,0)")
                c.fillStyle = g
                c.fillRect(x-r,y-r,2*r,2*r)
            }
            c.save()
            c.beginPath()
            c.rect(0,0,width,122)
            c.clip()
            const blue = "rgba(57,169,255,.26)"
            const gold = "rgba(255,163,53,.28)"
            const mint = "rgba(51,252,205,.21)"
            const lilac = "rgba(204,126,255,.19)"
            const hues = {orbi:[gold,blue],mira:[gold,gold],koda:[mint,lilac],
                rin:[gold,lilac],sei:[gold,"rgba(255,112,144,.18)"],nimi:[mint,blue],
                iva:[gold,gold],sol:[gold,mint]}[key]
            glow(192-span,key === "mira" ? 91 : 101,46,hues[0])
            glow(192+span,97,46,hues[1])
            glow(192,102,100,amber ? "rgba(197,119,63,.14)" : "rgba(55,141,212,.14)")
            c.restore()
            // Distant points of light remain fixed while crossing the deck.
            for (let i=0; i<26; ++i) {
                const sign = i%2 ? 1 : -1
                const px = 192 + sign*(46+(i*37+7)%(span-26))
                const py = 14+(i*23+sign*7)%71
                c.fillStyle = i%3 ? "#556b819a" : "#7acf9651"
                c.fillRect(px,py,1,1)
            }
        }
    }

    Rectangle { x: 192-scene.reach-25; y: 121; width: 2*scene.reach+50; height: 2; color: scene.base }
    Rectangle { x: 192-scene.reach-22; y: 121; width: 2*scene.reach+44; height: 1; color: scene.trim }
    Rectangle { x: 192-scene.reach-18; y: 123; width: 2*scene.reach+36; height: 2; color: "#70070b17" }
    Repeater {
        model: 2
        Item {
            id: side
            required property int index
            readonly property int sign: index ? 1 : -1
            readonly property var crop: scene.shelves[index]
            readonly property int stateCode: Math.floor(scene.stations/(index ? 9 : 1))%3-1
            x: 192+sign*scene.reach
            opacity: stateCode < 0 ? .68 : .9
            Behavior on opacity { enabled: scene.active; NumberAnimation { duration: 210; easing.type: Easing.InOutSine } }
            Rectangle { x:-25; y:119; width:50; height:4; color:scene.base }
            Rectangle { x:-23; y:118; width:46; height:1; color:scene.trim }
            Rectangle { x:-19; y:120; width:9; height:1; color:scene.light; opacity:.65 }
            Rectangle { x:14; y:120; width:4; height:1; color:scene.light; opacity:side.stateCode > 0 ? 1 : .3 }
            Image {
                objectName: "petDesk"+side.index
                source: "../pets/assets/scenes/desks.png"
                sourceClipRect: Qt.rect(Math.floor(side.crop[0]/6), Math.floor(side.crop[1]/6),
                                        Math.round(side.crop[2]/6), Math.round(side.crop[3]/6))
                width: side.crop[4]; height: Math.round(width*side.crop[3]/side.crop[2])
                x: -Math.round(width/2); y: 119-height
                // Resolve the original strokes once at logical pixel density.
                sourceSize: Qt.size(209,209)
                asynchronous: true
                smooth: scene.reduced
            }
            // A small reflection crosses the lit edge. No timer in a
            // hidden dock or while the user's animation setting is off.
            Item {
                x: side.sign*(side.index ? -17 : -12); y: side.index ? 71 : 63
                property real shine: 0
                opacity: scene.active ? shine : 0
                Rectangle { x: -2; width: 5; height: 1; color: scene.light }
                Rectangle { y: -3; width: 1; height: 7; color: scene.light }
                Rectangle { width: 1; height: 1; color: "#fffbe6" }
                SequentialAnimation on shine {
                    running: scene.active && scene.visible
                    loops: Animation.Infinite
                    PauseAnimation { duration: side.index ? 2670 : 1510 }
                    NumberAnimation { to: .94; duration: 300; easing.type: Easing.InSine }
                    NumberAnimation { to: 0; duration: 570; easing.type: Easing.OutSine }
                    PauseAnimation { duration: side.index ? 760 : 2520 }
                }
            }
            Repeater {
                model: 3
                Rectangle {
                    required property int index
                    x: -side.sign*(32 + index*4)
                    y: 123
                    width: 2; height: 1
                    color: scene.trim
                }
            }
        }
    }
    Image {
        visible: scene.middle > 0
        source: scene.centerProp ? scene.themePath+scene.centerProp+(scene.middle === 1 ? "-ready.png" : ".png") : ""
        x: 176; y: 95
        smooth: false; asynchronous: true
    }
}
