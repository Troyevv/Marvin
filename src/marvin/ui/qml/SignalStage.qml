import QtQuick
import "."
import "SignalMotion.js" as Motion

Rectangle {
    id: stage
    property string profile: Theme.profile
    property string mode: "idle"
    property bool allowSound: true
    property bool demonstration: false
    property bool sharedArtwork: false
    property double openingEpoch: 0
    property real openingShape: 1
    property real openingAmplitude: 0
    property real strokeScale: 1
    property real ribbonAmplitude: 0
    readonly property real ribbonFormation: Motion.formation(profile, age)
    property bool strip: false
    property bool calm: false
    property real stripPhase: 0
    property bool integrated: false
    property color fadeColor: color
    property color signalColor: accent
    property real energy: 1
    // The hardware path already interpolates amplitude in each ribbon.
    Behavior on energy { enabled: stage.cached; NumberAnimation { duration: Theme.motion(stage,true); easing.type: Theme.easing } }
    property bool showCaption: true
    property bool compact: false
    property bool finishedBoot: false
    readonly property bool moving: panel.preferences.animations && exposed && active
    property bool active: true
    readonly property bool exposed: visible && !!stage.Window.window?.visible && stage.Window.window.visibility !== Window.Minimized
    readonly property bool mar: profile === "marvin"
    readonly property color accent: mar ? "#a6d4ff" : "#ffb55e"
    readonly property string shownMode: mode === "boot" && !sharedArtwork && (finishedBoot || !panel.preferences.animations) ? "idle" : mode
    readonly property real duration: mar ? 6.4 : 6.2
    readonly property bool accelerated: GraphicsInfo.api !== GraphicsInfo.Software && GraphicsInfo.api !== GraphicsInfo.Unknown && (["idle","work"].includes(shownMode) || (!demonstration && shownMode !== "boot"))
    readonly property bool cached: !accelerated && (strip || ["idle","work"].includes(shownMode))
    property string caption: labels[shownMode] || ""
    readonly property int frameInterval: shownMode === "idle" ? 140 : 42
    readonly property var labels: ({boot:qsTranslate("SignalStage", "Start"), idle:qsTranslate("SignalStage", "Waiting"),listen:qsTranslate("SignalStage", "Receiving request"),work: demonstration ? qsTranslate("SignalStage", "Analysis") : qsTranslate("SignalStage", "Execution"),answer:qsTranslate("SignalStage", "Response"),voice:qsTranslate("SignalStage", "Voice output"),done:qsTranslate("SignalStage", "Complete"),alert:qsTranslate("SignalStage", "Needs attention"),offline:qsTranslate("SignalStage", "Offline")})
    property double start: Date.now()
    property double age: 0
    property double last: 0
    property int paintedFrames: 0
    property bool economize: false
    property double pacingEpoch: 0
    property int pacingFrames: 0
    property int lateFrames: 0
    property double previousPresentation: 0
    function observeFrame() {
        paintedFrames++;
        const now = Date.now();
        if (!pacingEpoch || now - pacingEpoch > 4000) {
            pacingFrames = 0; pacingEpoch = now;
        }
        if (previousPresentation && now-previousPresentation > 26) lateFrames++;
        previousPresentation = now;
        pacingFrames++;
        const elapsed = now - pacingEpoch;
        if (elapsed >= 2000) {
            const fps = 1000 * pacingFrames / elapsed;
            if (fps < 45 || lateFrames > pacingFrames * .10) economize = true;
            if (fps > 57 && lateFrames < pacingFrames * .025) economize = false;
            lateFrames = 0;
            pacingFrames = 0; pacingEpoch = now;
        }
    }
    property var scene
    signal skip()
    color: integrated ? "transparent" : mar ? "#090e15" : "#100e0b"
    border.width: integrated ? 0 : 1
    border.color: mar ? "#2b4053" : "#4b3823"
    radius: 12
    clip: true
    property bool soundStarted: false
    function playBootIfReady() {
        if (!soundStarted && mode === "boot" && !finishedBoot && moving && scene && allowSound && panel.preferences.sound) {
            soundStarted = true;
            IdentityAudio.start(stage);
        }
    }
    function reset() {
        start = Date.now(); age=0; last=0; finishedBoot=false;
        if (surface.available) surface.requestPaint();
        IdentityAudio.stop(stage);
        soundStarted = false;
        playBootIfReady();
    }
    function prepare() { scene=Motion.create(profile,panel.identityPaths(profile), compact ? 480 : 960); reset(); }
    onProfileChanged: if (scene) prepare()
    onModeChanged: if (scene) reset()
    onMovingChanged: {
        if (moving) playBootIfReady();
        else IdentityAudio.stop(stage);
        if (surface.available) surface.requestPaint();
    }
    Connections {
        target: panel
        function onPreferencesChanged() {
            if (!panel.preferences.sound) IdentityAudio.stop(stage);
            if (surface.available) surface.requestPaint();
        }
    }
    Component.onCompleted: if (!strip) prepare()
    Component.onDestruction: IdentityAudio.stop(stage)
    Timer {
        running: stage.moving && !(stage.sharedArtwork && stage.finishedBoot) && (stage.strip || (!stage.accelerated && !stage.cached))
        interval: stage.strip ? (stage.calm ? 100 : 32) : stage.frameInterval
        repeat: true
        onTriggered: {
            if (stage.strip) {
                stage.stripPhase += interval / 1000 * (stage.calm ? .24 : stage.mar ? 1.7 : 2.1);
                return;
            }
            stage.age=(Date.now()-stage.start)/1000;
            if (stage.mode==="boot" && stage.age>=stage.duration) stage.finishedBoot=true;
            if (!stage.accelerated) surface.requestPaint();
        }
    }
    Canvas {
        id: halo
        visible: !stage.integrated
        anchors.fill: parent
        opacity: stage.shownMode === "boot" ? .82 : 1
        onPaint: {
            if (!visible || !available || width <= 0 || !stage.exposed) return;
            const ctx = getContext("2d");
            ctx.reset();
            Motion.glow(ctx, width/2, height/2, width*.62,
                        stage.mar ? "166,212,255" : "255,181,94", .067);
        }
        Connections {
            target: stage
            function onProfileChanged() { if (halo.available) halo.requestPaint(); }
            function onExposedChanged() { if (stage.exposed && halo.available) halo.requestPaint(); }
        }
    }
    Canvas {
        id: surface
        visible: !stage.accelerated && !stage.cached
        antialiasing: true
        anchors.fill: parent
        onPaint: {
            if (stage.cached || stage.accelerated || !stage.scene || !stage.exposed || width<2 || height<2) return;
            const ctx=getContext("2d"); ctx.reset();
            const scale=height/390;
            ctx.scale(scale,scale);
            const elapsed=stage.moving ? stage.age : 1;
            const dt=stage.moving ? Math.min(.12,Math.max(.001,elapsed-stage.last)) : 1;
            Motion.paint(ctx,width/scale,390,stage.profile,stage.shownMode,elapsed,elapsed,panel.preferences.effectIntensity/100 * (stage.compact && stage.shownMode !== "boot" ? 1.65 : 1),stage.scene,dt,stage.sharedArtwork);
            if (stage.sharedArtwork) stage.ribbonAmplitude = stage.scene.amp * Math.min(1,width / scale / 440);
            stage.last=elapsed;
            stage.paintedFrames++;
        }
        onAvailableChanged: if (available) requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
    }
    Loader {
        anchors.fill: parent
        anchors.margins: 2
        active: stage.cached
        transform: Scale { origin.y: stage.height / 2; yScale: stage.energy * stage.openingShape / stage.strokeScale + (1 - stage.openingShape) * Math.max(.04, stage.openingAmplitude / 72) }
        sourceComponent: CachedWave {
            organic: stage.mar; ink: stage.signalColor; background: stage.fadeColor; moving: stage.moving
            integrated: stage.integrated
            sampledPhase: stage.strip ? stage.stripPhase : -1
            intensity: panel.preferences.effectIntensity / 100; working: stage.shownMode === "work"
        }
    }
    Repeater {
        id: ribbons
        model: stage.accelerated && (!stage.openingEpoch || stage.visible) ? (stage.integrated && !stage.strip && !stage.economize ? (stage.mar ? 9 : 7) : 5) : 0
        ShaderEffect {
            required property int index
            anchors.fill: parent
            mesh: GridMesh { resolution: Qt.size(stage.economize ? 96 : 192, 1) }
            id: ribbon
            property real phase: stage.strip ? stage.stripPhase : 1
            property real startPhase: 0
            property bool ready: false
            Component.onCompleted: {
                startPhase = stage.openingEpoch ? Math.max(0, (Date.now() - stage.openingEpoch) / 1000) : 0;
                ready = true;
            }
            UniformAnimator {
                target: ribbon
                uniform: "phase"
                from: ribbon.startPhase
                to: ribbon.startPhase + 6000
                duration: 6000000
                loops: Animation.Infinite
                running: ribbon.ready && stage.accelerated && !stage.strip && stage.moving
            }
            property real liveAmplitude: (({work:34, listen:25, answer:28, done:17, alert:14, offline:4})[stage.shownMode] ?? (stage.mar ? 33 : 25)) * panel.preferences.effectIntensity / 100 * (stage.integrated ? (stage.strip ? 2.5 : 3.2) * stage.energy : 1)
            property real amplitude: liveAmplitude * stage.openingShape / stage.strokeScale + stage.openingAmplitude * (1 - stage.openingShape)
            Behavior on liveAmplitude { NumberAnimation { duration: stage.strip && stage.moving ? 420 : Theme.motion(stage,true); easing.type: Theme.easing } }
            property real organic: stage.mar ? 1 : 0
            property real band: 2 * index / Math.max(1,ribbons.count - 1) - 1
            property vector2d extent: Qt.vector2d(width, height)
            property real dpr: Screen.devicePixelRatio * stage.strokeScale
            property color ink: stage.integrated ? stage.signalColor : stage.shownMode === "offline" ? Theme.muted : stage.shownMode === "alert" ? Theme.amber
                : stage.shownMode === "done" ? Theme.green : stage.accent
            Behavior on ink { ColorAnimation { duration: Theme.motion(stage,true) } }
            vertexShader: "signal.vert.qsb"
            fragmentShader: "signal.frag.qsb"
        }
    }
    Connections {
        target: stage.Window.window
        enabled: (stage.accelerated || stage.cached) && stage.moving
        function onFrameSwapped() { stage.observeFrame(); }
    }
    Txt {
        visible: stage.showCaption
        anchors.top: parent.top; anchors.left: parent.left; anchors.margins: 14
        color: stage.accent; size:12; strong:true; font.letterSpacing:1.25
        text: stage.profile.toUpperCase() + (stage.demonstration ? qsTranslate("SignalStage", "  /  PREVIEW") : "")
    }
    Txt {
        anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter; anchors.bottomMargin: 14
        size: 14; color: stage.accent; visible: !stage.integrated; text: stage.caption
    }
    MarvinButton {
        visible: stage.mode==="boot" && (stage.sharedArtwork || !stage.finishedBoot) && panel.preferences.animations
        anchors.right: parent.right; anchors.top:parent.top; anchors.margins:8
        text: qsTranslate("SignalStage", "Skip"); objectName:"skipStartup"; variant:"ghost"; typeSize:13
        onClicked: { stage.finishedBoot=true; IdentityAudio.stop(stage); stage.skip(); }
    }
    Rectangle {
        visible: stage.shownMode==="boot"; anchors.bottom: parent.bottom
        height:2; width: stage.width * Math.min(1,stage.age/stage.duration); color:stage.accent
    }
}
