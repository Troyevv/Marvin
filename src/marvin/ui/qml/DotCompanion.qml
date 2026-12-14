import QtQuick

Item {
    id: dot
    implicitWidth: 96
    implicitHeight: 96
    property string activity: "idle"
    property bool interactive: false
    property bool travelling: false
    property real expansion: 0
    property string actionText: ""
    signal activated()
    readonly property bool motion: activity !== "disabled" && Theme.motion(dot, true) > 0
    readonly property bool attentive: interactive && !travelling && hover.hovered
    readonly property real aimX: attentive ? Math.max(-1, Math.min(1, hover.point.position.x / width * 2 - 1)) : 0
    readonly property real aimY: attentive ? Math.max(-1, Math.min(1, hover.point.position.y / height * 2 - 1)) : 0
    readonly property var labels: ({
        unread: qsTranslate("DotCompanion", "New briefing"), waiting: qsTranslate("DotCompanion", "Awaiting publication"), pending: qsTranslate("DotCompanion", "Sending event from device"),
        sent: qsTranslate("DotCompanion", "Waiting for response"), running: qsTranslate("DotCompanion", "Recipient confirmed work started"), answered: qsTranslate("DotCompanion", "Response received"), error: qsTranslate("DotCompanion", "Information unavailable"), disabled: qsTranslate("DotCompanion", "Dot off")
    })
    readonly property string caption: labels[activity] || "Dot"
    readonly property color signalInk: activity === "error" ? Theme.danger : activity === "answered" ? Theme.green : activity === "unread" ? "#fbce95" : Theme.blue
    property real orbitImpulse: 0
    property real eyelid: 1
    property real drift: 0
    property real delight: 0
    property int variation: -1
    readonly property real smile: Math.min(1, delight * 7, (1 - delight) * 5)
    readonly property real pulse: Math.sin(Math.PI * delight)
    readonly property real hop: Math.sin(Math.PI * Math.max(0, Math.min(1, (delight - .16) / .70)))
    property real lookX: aimX
    property real lookY: aimY
    property real attention: attentive || activeFocus ? 1 : 0
    Behavior on lookX { NumberAnimation { duration: dot.motion ? 165 : 0 } }
    Behavior on lookY { NumberAnimation { duration: dot.motion ? 165 : 0 } }
    Behavior on attention { NumberAnimation { duration: dot.motion ? 180 : 0 } }
    function rejoice() {
        variation = (variation + 1) % 3;
        if (motion) {
            boost.from = orbitImpulse % 360;
            boost.to = boost.from + 56 + 8 * variation;
            boost.restart();
            joy.restart();
        }
    }
    NumberAnimation { id: boost; target: dot; property: "orbitImpulse"; duration: 490; easing.type: Easing.InOutSine }
    NumberAnimation { id: joy; target: dot; property: "delight"; from: 0; to: 1; duration: 410; easing.type: Easing.Linear }
    onMotionChanged: if (!motion) {
        joy.stop();
        boost.stop();
        delight = 0;
        blink.stop();
        eyelid = 1;
    }
    Timer {
        id: blinkClock
        interval: 2600
        repeat: true
        running: dot.motion
        onTriggered: {
            interval = 2300 + Math.floor(Math.random() * 3400);
            dot.drift = Math.random() * 5 - 2.5;
            if (!joy.running) blink.restart();
        }
    }
    Behavior on drift { NumberAnimation { duration: dot.motion ? 790 : 0; easing.type: Easing.InOutSine } }
    SequentialAnimation {
        id: blink
        NumberAnimation { target: dot; property: "eyelid"; to: .13; duration: 60 }
        PauseAnimation { duration: 34 }
        NumberAnimation { target: dot; property: "eyelid"; to: 1; duration: 105; easing.type: Easing.OutCubic }
    }
    activeFocusOnTab: interactive
    Accessible.role: interactive ? Accessible.Button : Accessible.Graphic
    Accessible.name: "Dot · " + (actionText || caption)
    Accessible.description: caption
    Accessible.onPressAction: if (interactive) activated()
    Keys.onSpacePressed: event => { if (!event.isAutoRepeat && interactive) activated(); }
    Keys.onReturnPressed: event => { if (!event.isAutoRepeat && interactive) activated(); }
    HoverHandler { id: hover; enabled: dot.interactive; cursorShape: Qt.PointingHandCursor }
    TapHandler { enabled: dot.interactive; onTapped: dot.activated() }
    Item {
        id: art
        anchors.centerIn: parent
        width: 100; height: 100
        scale: Math.min(dot.width, dot.height) / 100
        opacity: dot.activity === "disabled" ? .47 : 1
        Image {
            anchors.centerIn: parent
            width: 110; height: width
            source: "icons/dot-aura.svg"
            opacity: .58 + .28 * dot.attention + .12 * dot.smile + (dot.activity === "unread" ? .18 : 0)
        }
        // The inclined track is fixed in space. Its satellites pass behind and in front of the face.
        Item {
            id: track
            anchors.centerIn: parent
            width: 95; height: 38
            rotation: -24
            scale: 1 + .35 * dot.expansion
            Canvas {
                anchors.fill: parent
                onPaint: {
                    const c = getContext("2d");
                    c.reset(); c.beginPath(); c.ellipse(1, 1, width - 2, height - 2);
                    c.strokeStyle = "#897693"; c.lineWidth = 1; c.stroke();
                }
            }
        }
        Item {
            id: floatRig
            x: 14; y: 12; width: 72; height: 72
            SequentialAnimation on y {
                running: dot.motion; loops: Animation.Infinite
                YAnimator { from: 12; to: 9.6; duration: 1350; easing.type: Easing.InOutSine }
                YAnimator { from: 9.6; to: 14.4; duration: 2540; easing.type: Easing.InOutSine }
                YAnimator { from: 14.4; to: 12; duration: 1280; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on rotation {
                running: dot.motion; loops: Animation.Infinite
                RotationAnimator { from: -2; to: 2.5; duration: 2350; easing.type: Easing.InOutSine; direction: RotationAnimator.Numerical }
                RotationAnimator { from: 2.5; to: -2; duration: 2100; easing.type: Easing.InOutSine; direction: RotationAnimator.Numerical }
            }
            SequentialAnimation on scale {
                running: dot.motion; loops: Animation.Infinite
                ScaleAnimator { from: 1; to: 1.038; duration: 1960; easing.type: Easing.InOutSine }
                ScaleAnimator { from: 1.038; to: 1; duration: 1720; easing.type: Easing.InOutSine }
            }
            Item {
                id: body
                x: dot.drift * .5 + (dot.variation === 2 ? 3 * dot.hop : 0) + dot.lookX * 1.4
                y: - (dot.variation === 1 ? 12 : 9) * dot.hop
                width: 72; height: 72
                rotation: dot.drift + 6 * dot.lookX + (dot.variation === 1 ? -10 : dot.variation === 2 ? 13 : 7) * dot.pulse * Math.sin(dot.delight * (dot.variation === 2 ? 9 : 7))
                readonly property real squash: dot.smile * (.13 * Math.cos(dot.delight * 9))
                transform: Scale {
                    origin.x: 36; origin.y: 55
                    xScale: 1 + .065 * dot.attention + body.squash
                    yScale: 1 + .065 * dot.attention - body.squash
                }
                Image { anchors.fill: parent; source: "icons/dot-body.svg"; sourceSize: Qt.size(192,192); mipmap: true }
                Item {
                    x: dot.lookX * 3; y: dot.lookY * 2
                    width: 72; height: 72
                    Item {
                        width: 72; height: 72
                        rotation: -8
                        opacity: 1 - dot.smile
                        Repeater {
                            model: 2
                            Rectangle {
                                required property int index
                                x: 24 + index * 16; y: 37.5 - height / 2
                                width: 6; height: 9 * dot.eyelid; radius: 3; color: "#302737"
                            }
                        }
                    }
                    Image { anchors.fill: parent; source: "icons/dot-joy.svg"; sourceSize: Qt.size(192,192); opacity: dot.smile }
                }
            }
        }
        // Render-thread transforms carry the satellites around an inclined plane.
        // The inverse rotation keeps the small spheres round under its foreshortening.
        Repeater {
            model: 2
            Item {
                id: plane
                required property int index
                anchors.centerIn: parent
                width: 92; height: 92
                rotation: track.rotation
                scale: track.scale
                z: index ? -.1 : 1
                Item {
                    anchors.fill: parent
                    transform: Scale { origin.x: 46; origin.y: 46; yScale: .40 }
                    Item {
                        anchors.fill: parent
                        rotation: (plane.index ? 102 : -47) + dot.orbitImpulse + 32 * dot.expansion
                        Item {
                            anchors.fill: parent
                            RotationAnimator on rotation {
                                running: dot.motion; loops: Animation.Infinite; from: 0; to: 360; duration: 18300
                            }
                            Item {
                                x: 92; y: 46
                                RotationAnimator on rotation {
                                    running: dot.motion; loops: Animation.Infinite; from: 0; to: -360; duration: 18300
                                    direction: RotationAnimator.Numerical
                                }
                                Item {
                                    rotation: -(plane.index ? 102 : -47) - dot.orbitImpulse - 32 * dot.expansion
                                    transformOrigin: Item.TopLeft
                                    Rectangle {
                                        id: bead
                                        anchors.centerIn: parent
                                        width: plane.index ? 5 : 10; height: width; radius: width/2
                                        transform: Scale { origin.x: bead.width/2; origin.y: bead.height/2; yScale: 2.5 }
                                        color: plane.index ? "#c8abe9" : "#f3ce9d"; border.color: "#493c51"
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        Repeater {
            model: 6
            Rectangle {
                required property int index
                readonly property real angle: index * 1.047 + .35 * dot.variation
                readonly property real travel: 30 + 28 * dot.delight
                visible: dot.smile > .02
                x: 50 + Math.cos(angle) * travel; y: 45 + Math.sin(angle) * travel
                width: index % 2 ? 3 : 4.5; height: width; radius: width / 2
                color: index % 2 ? "#e5b7f7" : "#ffe0a6"; opacity: dot.smile * (1 - dot.delight * .65)
            }
        }
        Rectangle {
            visible: !["idle", "disabled"].includes(dot.activity)
            x: 66; y: 64; width: 23; height: width; radius: 12
            color: Theme.bg; border.color: dot.signalInk
            Glyph {
                anchors.centerIn: parent; width: 14; height: 14; color: dot.signalInk
                symbol: ({ unread: "book-open", waiting: "timer", pending: "arrows-clockwise", sent: "clock", running: "pulse", answered: "check-circle", error: "warning" })[dot.activity] || "clock"
            }
        }
    }
    Rectangle {
        anchors.fill: parent; radius: width / 2; color: "transparent"
        visible: dot.activeFocus; border.color: Theme.blue
    }
}
