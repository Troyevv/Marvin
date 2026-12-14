import QtQuick

Item {
    id: passage
    required property Item berth
    required property string page
    required property string activity
    required property bool canOpen
    signal navigate(string destination)
    signal readLatest()
    signal displayed()
    readonly property alias attentive: companion.attentive
    property bool moving: false
    property bool forward: false
    property real progress: 0
    property rect home: Qt.rect(0,0,96,96)
    property rect dock: Qt.rect(0,0,72,72)
    readonly property bool canAnimate: Theme.motion(passage, true) > 0
    readonly property bool onRoute: page === "overview" || page === "briefing"
    readonly property real crest: Math.sin(Math.PI * progress)
    readonly property real aperture: !moving ? 1 : page === "overview" ? 1 - stage(.12,.49) : stage(.50,.83)
    clip: true
    function stage(start, end) {
        const t = Math.max(0, Math.min(1, (progress - start) / (end - start)));
        return t * t * (3 - 2 * t);
    }
    function measure() {
        if (!berth || !berth.width || !berth.height) return;
        const box = berth.mapToItem(passage, 0, 0, berth.width, berth.height);
        if (page === "overview") home = box;
        if (page === "briefing") dock = box;
    }
    function refresh() {
        measure();
        // Loader creates the destination before layouts polish their final coordinates.
        Qt.callLater(measure);
    }
    function settle() {
        motion.stop();
        joyHold.stop();
        const dest = forward ? "briefing" : "overview";
        if (page !== dest) navigate(dest);
        progress = forward ? 1 : 0;
        moving = false;
        if (forward) displayed();
    }
    function cancel() {
        motion.stop();
        joyHold.stop();
        moving = false;
    }
    function travel(toBriefing, celebrate) {
        if (!onRoute || (toBriefing && !canOpen)) return;
        if (moving && forward === toBriefing) return;
        if (!moving && (page === "briefing") === toBriefing) return;
        const starting = !moving;
        joyHold.stop();
        motion.stop();
        if (starting) {
            measure();
            progress = page === "overview" ? 0 : 1;
        }
        forward = toBriefing;
        moving = true;
        if (toBriefing && starting) readLatest();
        if (!canAnimate || !berth) { settle(); return; }
        if (celebrate && starting && toBriefing) {
            companion.rejoice();
            joyHold.restart();
        } else runMotion();
    }
    function runMotion() {
        motion.to = forward ? 1 : 0;
        motion.duration = Math.max(1, 1170 * Math.abs(motion.to - progress));
        motion.start();
    }
    onProgressChanged: {
        if (!moving) return;
        if (progress >= .5 && forward && page === "overview") navigate("briefing");
        else if (progress <= .5 && !forward && page === "briefing") navigate("overview");
    }
    onBerthChanged: if (moving) refresh()
    onWidthChanged: if (moving) refresh()
    onHeightChanged: if (moving) refresh()
    onCanAnimateChanged: if (!canAnimate && moving) settle()
    Connections {
        target: passage.berth
        function onWidthChanged() { if (passage.moving) passage.refresh(); }
        function onHeightChanged() { if (passage.moving) passage.refresh(); }
        function onXChanged() { if (passage.moving) passage.refresh(); }
        function onYChanged() { if (passage.moving) passage.refresh(); }
    }
    Timer { id: joyHold; interval: 400; onTriggered: passage.runMotion() }
    NumberAnimation { id: motion; target: passage; property: "progress"; easing.type: Easing.Linear; onFinished: passage.settle() }
    // Both halves meet at the same stationary centre while the page is laid out.
    readonly property real inbound: stage(0,.47)
    readonly property real outbound: stage(.54,1)
    readonly property real peakSize: Math.min(178, Math.min(width,height) * .32)
    function path(a, middle, b) { return a + (middle - a) * inbound + (b - middle) * outbound; }
    Image {
        visible: passage.moving && passage.crest > .02
        anchors.centerIn: parent
        width: Math.min(parent.width, parent.height) * (.28 + .84 * passage.crest)
        height: width
        source: "icons/dot-aura.svg"
        opacity: .43 * passage.crest * passage.crest
    }
    DotCompanion {
        id: companion
        objectName: "sharedDot"
        parent: passage.moving || !passage.berth ? passage : passage.berth
        visible: passage.visible && passage.onRoute && (passage.moving || !!passage.berth)
        width: passage.moving ? passage.path(passage.home.width, passage.peakSize, passage.dock.width) : parent.width
        height: width
        x: passage.moving ? passage.path(passage.home.x + passage.home.width/2, passage.width/2, passage.dock.x + passage.dock.width/2) - width/2 : 0
        y: passage.moving ? passage.path(passage.home.y + passage.home.height/2, passage.height/2, passage.dock.y + passage.dock.height/2) - height/2 : 0
        expansion: passage.moving ? passage.crest : 0
        travelling: passage.moving
        activity: passage.activity
        interactive: passage.canOpen || passage.page === "briefing" || passage.moving
        actionText: passage.page === "overview" ? qsTranslate("DotPassage", "Open daily briefing") : qsTranslate("DotPassage", "Return to overview")
        onActivated: {
            // Coalesce a double click during the smile. During flight the same Dot can turn back.
            if (joyHold.running) return;
            if (passage.moving) passage.travel(!passage.forward, false);
            else if (passage.page === "overview") passage.travel(true,true);
            else shell.closeBriefing();
        }
    }
}
