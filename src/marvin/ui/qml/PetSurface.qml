import QtQuick
import "."

Item {
    id: stage
    objectName: "petSurface"
    readonly property string resident: panel.preferences.petCharacter
    readonly property bool moving: panel.preferences.animations
    readonly property real ratio: panel.preferences.petSize / 192
    readonly property string assets: "../pets/assets/"
    readonly property string themePath: assets + "scenes/" + Theme.profile + "/"
    readonly property color ink: Theme.warm ? "#332522" : "#132530"
    readonly property real pixels: Screen.devicePixelRatio * shell.zoom
    readonly property real stride: Math.min(78, Math.max(0, Math.floor(width / (2 * ratio)) - 83))
    property real origin: 0
    property real destination: 0
    readonly property real position: origin + (destination - origin) * sprite.path
    readonly property real lift: sprite.elevation
    property real workStart: 0
    property real duration: 0
    property int step: 0
    property int stations: 13
    property var props: []
    property int paintedFrames: 0
    property bool initialized: false
    property bool received: false
    property string residentName: ""
    readonly property bool ready: received && sprite.ready && !pets.unavailable
    onReadyChanged: if (ready) Qt.callLater(observeChannel)
    // Observe the same confirmed channel as the status line. The first
    // sample after loading a resident is a baseline, never a reconnection.
    readonly property string channel: shell.channel
    // viaServer and serverState are separate bindings of the same snapshot.
    // Read their settled value once, after both bindings have updated.
    function observeChannel() {
        if (ready && visible && moving) pets.connection(channel);
    }
    onChannelChanged: if (ready && moving) Qt.callLater(observeChannel)
    function snap(value) { return Math.round(value * pixels) / pixels; }
    function select() {
        if (!initialized || !visible) return;
        received = false;
        residentName = "";
        timeline.stop();
        response.stop();
        say.stop();
        dismiss.stop();
        remark.stamp = -1;
        remark.opacity = 0;
        sprite.reset();
        origin = destination = step = 0;
        sprite.job = sprite.reaction = "";
        sprite.phase = "rest";
        sprite.clip = "hold";
        sprite.t = 0;
        pets.select(resident, moving);
    }
    onResidentChanged: select()
    onMovingChanged: select()
    Component.onCompleted: { initialized = true; select(); }
    NumberAnimation {
        id: timeline
        target: sprite
        property: "t"
        to: 1
        easing.type: Easing.Linear
    }
    Connections {
        target: pets
        function onFrameChanged(frame) {
            if (!stage.initialized || !stage.visible) return;
            if (!stage.received) {
                stage.props = pets.objects.slice()
                stage.residentName = frame.name
            }
            const progress = frame.duration ? frame.elapsed / frame.duration : 0;
            const play = !stage.received || sprite.phase !== frame.phase || sprite.clip !== frame.clip
                         || sprite.reaction !== frame.reaction
                         || sprite.t - progress > .5;
            stage.stations = frame.stations;
            stage.step = frame.step;
            stage.origin = frame.origin;
            stage.destination = frame.target;
            sprite.phase = frame.phase;
            sprite.clip = frame.clip;
            sprite.job = frame.job;
            sprite.reaction = frame.reaction;
            if (play) {
                timeline.stop();
                stage.workStart = frame.workStart;
                stage.duration = frame.duration;
                sprite.t = progress;
                if (stage.moving && !frame.step && (frame.clip !== "hold" || ["rise","travel","settle"].includes(frame.phase))) {
                    timeline.from = progress;
                    timeline.duration = Math.max(1, Math.round(frame.duration - frame.elapsed));
                    timeline.start();
                }
            }
            sprite.present(frame);
            if (frame.phase === "rise" && say.running) {
                say.stop()
                dismiss.start()
            }
            if (stage.moving && frame.aside && remark.stamp !== frame.asideAt) {
                dismiss.stop()
                say.stop();
                remark.opacity = 0;
                remark.line = frame.aside;
                remark.stamp = frame.asideAt;
                remark.rightSide = stage.position < 0 || (stage.position === 0 && !moment.rightShelf);
                say.restart();
            }
            stage.received = true;
            stage.paintedFrames++;
        }
    }
    component PixelImage: Image {
        asynchronous: true
        cache: false
        smooth: false
        mipmap: false
    }
    PixelImage {
        objectName: "petFallback"
        visible: pets.unavailable || sprite.failed
        source: visible ? stage.assets + stage.resident + "/portrait.png" : ""
        width: implicitWidth * stage.ratio
        height: implicitHeight * stage.ratio
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 7 * stage.ratio
    }
    Item {
        id: world
        visible: stage.ready
        width: 384; height: 128
        x: stage.snap((stage.width - width * stage.ratio) / 2)
        y: stage.snap(stage.height - height * stage.ratio)
        scale: stage.ratio
        transformOrigin: Item.TopLeft
        readonly property real offset: stage.position * stage.stride / 91
        PetScene {
            anchors.fill: parent
            resident: stage.resident
            stride: stage.stride
            warm: Theme.warm
            reduced: sprite.reduced
            stations: stage.stations
            active: stage.moving && stage.ready && !sprite.phase.startsWith("sleep")
            themePath: stage.themePath
            centerProp: stage.props[1] || ""
        }
        PetMoment {
            id: moment
            resident: stage.resident
            reach: stage.stride + 55
            offset: world.offset
            job: sprite.job
            workMs: stage.workStart + stage.duration * sprite.t
            progress: sprite.t
            phase: sprite.phase
            reduced: sprite.reduced
        }
        Rectangle {
            x: 192 + world.offset - width/2; y: 119
            width: 50 - stage.lift; height: 5; radius: 3
            color: "#060910"; opacity: .43 - stage.lift * .04
        }
        Item {
            id: deck
            objectName: "petDeck"
            visible: stage.lift > 0
            x: 158 + world.offset; y: 120 - stage.lift
            width: 68; height: 9
            opacity: Math.min(1, stage.lift/3)
            readonly property real thrust: sprite.phase === "travel"
                ? Math.pow(4 * sprite.t * (1-sprite.t), 2) : 0
            readonly property color rim: Theme.warm ? "#e1a564" : "#7cbbd1"
            readonly property color metal: Theme.warm ? "#674835" : "#304964"
            readonly property color light: Theme.warm ? "#ffda8b" : "#8df5f3"
            Rectangle {
                width: parent.width; height: 7; radius: 3.5
                border.color: stage.ink
                gradient: Gradient {
                    GradientStop { position: 0; color: deck.rim }
                    GradientStop { position: .5; color: deck.metal }
                    GradientStop { position: 1; color: stage.ink }
                }
            }
            Rectangle { x: 3; y: 1; width: 62; height: 1; color: deck.rim }
            Rectangle { x: 24; y: 3; width: 20; height: 1; color: deck.rim }
            Rectangle { x: 8; y: 5; width: 52; height: 2; color: stage.ink }
            Repeater {
                model: 2
                Item {
                    required property int index
                    x: index ? 49 : 7
                    Rectangle {
                        x: -5; y: 2; width: 22; height: 8; radius: 4
                        color: deck.light; opacity: .08 + .18 * deck.thrust
                    }
                    Rectangle { y: 3; width: 12; height: 3; color: stage.ink }
                    Rectangle { x: 1; y: 4; width: 10; height: 2; color: deck.light }
                    Rectangle { x: 2; y: 6; width: 8; height: 2; color: deck.light; opacity: .42 + .4 * deck.thrust }
                    Rectangle { x: 3; y: 8; width: 6; height: 1; color: deck.light; opacity: .18 + .32 * deck.thrust }
                }
            }
        }
        PetActor {
            id: sprite
            resident: stage.resident
            moving: stage.moving
            reduced: stage.pixels*stage.ratio < 1
            distance: (stage.destination - stage.origin) * stage.stride / 91
            x: 192 + world.offset - width/2
            y: 0
            onFailedChanged: if (failed) pets.resourceError()
        }
        PetSparks {
            actor: sprite
            scenePlaying: moment.visible
            toLeft: remark.rightSide
            x: 192 + world.offset - width/2
        }
        Item {
            id: interaction
            objectName: "petInteraction"
            x: 146 + world.offset; y: 3; width: 92; height: 122
            enabled: stage.moving && stage.ready
            activeFocusOnTab: enabled
            Accessible.role: enabled ? Accessible.Button : Accessible.Graphic
            Accessible.name: stage.residentName
            Accessible.description: remark.visible ? remark.line : enabled ? "Поздороваться" : ""
            Accessible.onPressAction: greet(false)
            Keys.onSpacePressed: event => { if (!event.isAutoRepeat) greet(false) }
            Keys.onReturnPressed: event => { if (!event.isAutoRepeat) greet(false) }
            Keys.onEnterPressed: event => { if (!event.isAutoRepeat) greet(false) }
            function greet(left) {
                if (enabled && pets.interact("tap", left)) {
                    const reach = stage.resident === "iva" && !left ? 56 : 49
                    flash.x = width/2 + (left ? -reach : reach) - flash.width/2
                    response.restart()
                }
            }
            Rectangle {
                anchors.fill: parent
                visible: interaction.activeFocus && interaction.enabled
                color: "transparent"
                radius: 12
                border.color: Theme.blue
                border.width: 2 / stage.ratio
            }
            HoverHandler {
                cursorShape: Qt.PointingHandCursor
                onHoveredChanged: if (hovered) pets.interact("notice", point.position.x < interaction.width/2)
            }
            TapHandler {
                onTapped: eventPoint => interaction.greet(eventPoint.position.x < interaction.width/2)
            }
            // Immediate acknowledgement, even if the hands still need to
            // finish a stroke. Draw once and move the badge as a unit.
            Canvas {
                id: flash
                objectName: "petTap"
                property real progress: 0
                readonly property var mark: ({
                    koda: ["#......",".#.....","..+....",".#.....","#..####"],
                    iva:  ["....#..","...##.#","...####","..+#...",".##....","##....."],
                    orbi: ["...#...",".+.#...","..###..","###+###","..###..","...#.+.","...#..."],
                    nimi: ["...#...","..#.#..",".#...#.","#..+..#",".#...#.","..#.#..","...#..."],
                    sol:  [".....##","....###","##..##.","###.#..",".##+...","...#...","...#..."],
                    mira: ["##...##","###+###","#.#.#.#","###.###","#.#.#.#","###+###","...+..."],
                    rin:  ["...####","...#..#","...#..#","...#.##",".###.##",".##...."],
                    sei:  [".+.+...","..+....","#####..","#...#.#","#...##.",".###...","#######"]
                })[stage.resident]
                width: 18; height: 18
                y: 48 - height/2 - Math.round(19 * progress * (2-progress))
                scale: Math.max(1, .84/stage.ratio)
                opacity: Math.min(1, 7*progress, 3*(1-progress))
                visible: response.running && parent.enabled
                smooth: false
                onVisibleChanged: if (visible) requestPaint()
                onPaint: {
                    const c = getContext("2d")
                    c.clearRect(0,0,width,height)
                    if (!mark) return
                    for (let y=0; y<mark.length; ++y) {
                        for (let x=0; x<mark[y].length; ++x) {
                            const pixel = mark[y][x]
                            if (pixel === ".") continue
                            c.fillStyle = stage.ink
                            c.fillRect(2+x*2, 3+y*2, 2, 2)
                            c.fillStyle = pixel === "+" ? "#fff6cf" : remark.accent
                            c.fillRect(2+x*2, 2+y*2, 2, 2)
                        }
                    }
                }
                NumberAnimation {
                    id: response
                    target: flash
                    property: "progress"
                    from: 0; to: 1; duration: 540
                }
            }
        }
    }
    Rectangle {
        id: remark
        objectName: "petAside"
        property real stamp: -1
        property string line: ""
        property bool rightSide: true
        readonly property real center: stage.width / 2 + world.offset * stage.ratio
        readonly property real gap: (stage.resident === "iva" ? 60 : 54) * stage.ratio + 8
        readonly property color accent: ({
            koda: "#e5a0cb", iva: "#ffb06e", orbi: "#95caff", nimi: "#7ce9e0",
            sol: "#b9de80", mira: "#f6a4ae", rin: "#abafff", sei: "#ffcd88"
        })[stage.resident] || "#ead9c2"
        // Leave the full opposite side available when standing by a desk.
        readonly property real room: (rightSide ? stage.width - center : center) - gap - 5
        width: Math.max(0, Math.min(152, room, Math.max(98, Math.ceil(measure.advanceWidth) + 22)))
        height: words.implicitHeight + 14
        x: stage.snap(Math.max(4, Math.min(stage.width - width - 4,
                                          rightSide ? center + gap : center - gap - width)))
        // Even a two-line reply from a small resident clears the desk below.
        y: stage.snap(Math.max(2, Math.min(stage.height - height - 58*stage.ratio - 5,
                                          stage.height - 114 * stage.ratio)))
        radius: 8
        color: Theme.warm ? "#302427" : "#192738"
        border.color: Qt.rgba(accent.r, accent.g, accent.b, .58)
        visible: opacity > 0 && stage.ready && stage.moving && width >= 96 && height <= stage.height
        // Keep the text upright and stationary. A pair of pixels points
        // toward the speaker without taking space from the sentence.
        Rectangle {
            x: remark.rightSide ? -4 : remark.width
            y: 19; width: 4; height: 4
            color: remark.accent
            Rectangle {
                x: remark.rightSide ? -4 : 6
                y: 3; width: 2; height: 2; color: parent.color
            }
        }
        opacity: 0
        TextMetrics {
            id: measure
            font: words.font
            text: remark.line
        }
        Text {
            id: words
            anchors.centerIn: parent
            width: Math.max(1, parent.width - 18)
            text: remark.line
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.family: Theme.family
            font.pixelSize: 12
            color: Theme.warm ? "#fff1ea" : "#eef6ff"
        }
        NumberAnimation { id: dismiss; target: remark; property: "opacity"; to: 0; duration: 155 }
        SequentialAnimation {
            id: say
            PauseAnimation { duration: 95 }
            NumberAnimation { target: remark; property: "opacity"; from: 0; to: 1; duration: 175; easing.type: Easing.OutCubic }
            PauseAnimation { duration: Math.max(1970, Math.min(2550, remark.line.length * 74)) }
            NumberAnimation { target: remark; property: "opacity"; to: 0; duration: 200 }
        }
    }
}
