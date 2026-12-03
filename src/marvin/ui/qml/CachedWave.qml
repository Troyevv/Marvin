import QtQuick

// The software scene graph slides periodic, retained strips. Paint only when the geometry,
// profile or intensity changes. The two ends have identical value and derivative.
Item {
    id: wave
    required property bool integrated
    required property bool organic
    required property color ink
    required property color background
    required property bool moving
    required property real intensity
    property real sampledPhase: -1
    required property bool working
    clip: true
    Repeater {
        id: strands
        model: wave.integrated ? (wave.organic ? 7 : 5) : 3
        Canvas {
            id: strip
            required property int index
            width: Math.ceil(wave.width) * 2
            height: wave.height
            antialiasing: true
            readonly property real strength: wave.intensity * (wave.working ? 1.35 : 1)
            readonly property color stroke: wave.ink
            readonly property bool organic: wave.organic
            onStrokeChanged: requestPaint()
            onStrengthChanged: requestPaint()
            onOrganicChanged: requestPaint()
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            x: wave.sampledPhase < 0 ? 0 : -(wave.sampledPhase / ((organic ? 6.8 : 5.1) + index * .8) % 1) * width / 2
            XAnimator {
                target: strip
                from: 0
                to: -strip.width / 2
                duration: (strip.organic ? 6800 : 5100) + strip.index * 800
                loops: Animation.Infinite
                running: wave.moving && wave.visible && wave.sampledPhase < 0
            }
            onPaint: {
                if (!available || !width || !height) return;
                const ctx = getContext("2d");
                ctx.reset();
                const tile = width / 2, samples = Math.max(64, Math.min(360, Math.ceil(tile / 2)));
                ctx.strokeStyle = stroke;
                const center = (strands.count - 1) / 2;
                const band = (index-center)/center;
                ctx.globalAlpha = index === center ? .97 : .22 + .18*(1-Math.abs(band));
                ctx.setLineDash(wave.integrated && Math.abs(band) > .75 ? (organic ? [1, 4] : [3, 4]) : []);
                ctx.lineWidth = index === center ? 2 : 1.15;
                ctx.beginPath();
                for (let i = 0; i <= 2 * samples; i++) {
                    const phase = (i % samples) / samples * Math.PI * 2;
                    let signal = Math.sin(phase * 3 + band) * .65 + Math.sin(phase * 7 + band * .6) * .35;
                    if (!organic) signal = Math.round(signal * 5) / 5;
                    const x = tile * i / samples;
                    const spread = organic ? Math.cos(phase*2+band*.75) : 1;
                    const y = height * (.50 + strength * (signal * (wave.integrated ? .24 : .14) + band * spread * .11));
                    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                }
                ctx.stroke();
            }
        }
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: wave.background }
            GradientStop { position: .33; color: "transparent" }
            GradientStop { position: .67; color: "transparent" }
            GradientStop { position: 1; color: wave.background }
        }
    }
}
