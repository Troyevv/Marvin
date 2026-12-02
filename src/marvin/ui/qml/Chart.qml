import QtQuick

Canvas {
    id: chart
    property var points: panel.hardware.series || []
    property var keys: ["cpu", "gpu"]
    property bool grid: true
    property int period: 60
    readonly property var colors: ({
                                       cpu: "#91aaff",
                                       gpu: "#b8a2e3",
                                       ram: "#85b5aa",
                                       vram: "#dab48b"
                                   })
    onPointsChanged: requestPaint()
    onKeysChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onPaint: {
        const ctx = getContext("2d");
        ctx.reset();
        const left = grid ? 41 : 0, top = grid ? 12 : 2, right = width - (grid ? 24 : 0), bottom = height - (grid ? 29 :
                                                                                                                    2);
        if (right <= left || bottom <= top)
            return;
        if (grid) {
            ctx.font = "13px '" + Theme.family + "'";
            ctx.fillStyle = "#adb5c2";
            for (let i = 0; i <= 4; i++) {
                const y = bottom - (bottom - top) * i / 4;
                ctx.textAlign = "right";
                ctx.fillText(i * 25 + "%", left - 8, y + 4);
                ctx.setLineDash([3, 5]);
                ctx.strokeStyle = "#30343c";
                ctx.lineWidth = 1;
                ctx.beginPath();
                ctx.moveTo(left, y);
                ctx.lineTo(right, y);
                ctx.stroke();
                ctx.textAlign = "center";
                ctx.fillText(i === 4 ? "сейчас" : "−" + (period * (4 - i) / 4) + " с", left + (right - left) * i / 4,
                             bottom + 20);
            }
            ctx.setLineDash([]);
        }
        for (const key of keys) {
            let active = false;
            ctx.beginPath();
            ctx.strokeStyle = colors[key];
            ctx.lineWidth = grid ? 2 : 1.6;
            for (const p of points) {
                if (p[key] === null || p[key] === undefined) {
                    active = false;
                    continue;
                }
                const start = points[0].x;
                const fraction = grid ? p.x : (p.x - start) / Math.max(0.00001, 1 - start);
                const x = left + (right - left) * fraction, y = bottom - (bottom - top) * p[key] / 100;
                if (active && !p.gap)
                    ctx.lineTo(x, y);
                else
                    ctx.moveTo(x, y);
                active = true;
            }
            ctx.stroke();
        }
    }
}
