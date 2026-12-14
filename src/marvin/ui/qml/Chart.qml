import QtQuick
import QtQuick.Layouts

Canvas {
    id: graph
    antialiasing: true
    HoverHandler {
        id: hover
        enabled: graph.grid
    }
    readonly property var inspected: {
        if (!hover.hovered || !points.length)
            return null;
        const fraction = (hover.point.position.x - 48) / Math.max(1, width - 80);
        if (fraction < points[0].x || fraction > 1)
            return null;
        return points.reduce((best, item) => Math.abs(item.x - fraction) < Math.abs(best.x - fraction) ? item : best);
    }
    Card {
        visible: !!graph.inspected
        width: Math.min(175, graph.width)
        height: implicitHeight
        x: Math.min(graph.width - width, Math.max(0, hover.point.position.x + 12))
        y: Math.max(0, Math.min(graph.height - height, hover.point.position.y - height - 6))
        pad: 10
        spacing: 4
        Repeater {
            model: graph.keys
            Pair {
                required property string modelData
                Layout.fillWidth: true
                label: modelData.toUpperCase()
                value: graph.inspected?.[modelData] == null ? "—" : Math.round(graph.inspected[modelData]) + "%"
            }
        }
    }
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
    property real lastSegment: 1
    onLastSegmentChanged: requestPaint()
    NumberAnimation {
        id: segment
        target: graph
        property: "lastSegment"
        from: 0
        to: 1
        duration: Theme.motion(graph, true)
        easing.type: Theme.easing
    }
    readonly property bool shown: visible && !!graph.Window.window?.visible && graph.Window.window.visibility !== Window.Minimized
    onShownChanged: {
        if (shown)
            requestPaint();
        else
            segment.stop();
    }
    onPointsChanged: {
        if (!shown)
            return;
        if (grid && points.length > 1 && Theme.motion(graph, true))
            segment.restart();
        else {
            segment.stop();
            lastSegment = 1;
            requestPaint();
        }
    }

    onKeysChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onPaint: {
        const ctx = getContext("2d");
        ctx.reset();
        const left = grid ? 48 : 0, top = grid ? 12 : 2, right = width - (grid ? 32 : 0), bottom = height - (grid ? 29 : 2);
        if (right <= left || bottom <= top)
            return;
        if (grid) {
            ctx.font = "14px '" + Theme.family + "'";
            ctx.fillStyle = "#adb5c2";
            for (let i = 0; i <= 4; i++) {
                const y = bottom - (bottom - top) * i / 4;
                ctx.textAlign = "right";
                ctx.fillText(i * 25 + "%", left - 8, y + 4);
                ctx.setLineDash([3, 5]);
                ctx.strokeStyle = Theme.border;
                ctx.lineWidth = 1;
                ctx.beginPath();
                ctx.moveTo(left, y);
                ctx.lineTo(right, y);
                ctx.stroke();
                ctx.textAlign = "center";
                ctx.fillText(i === 4 ? qsTranslate("Chart", "now") : "−" + (period * (4 - i) / 4) + qsTranslate("Chart", " s"), left + (right - left) * i / 4, bottom + 20);
            }
            ctx.setLineDash([]);
        }
        for (const key of keys) {
            const isolated = [];
            let active = false, px = 0, py = 0;
            ctx.beginPath();
            ctx.strokeStyle = colors[key];
            ctx.lineWidth = grid ? 2 : 1.6;
            for (let index = 0; index < points.length; index++) {
                const p = points[index];
                if (p[key] === null || p[key] === undefined) {
                    active = false;
                    continue;
                }
                const start = points[0].x;
                const fraction = grid ? p.x : (p.x - start) / Math.max(0.00001, 1 - start);
                const x = left + (right - left) * fraction, y = bottom - (bottom - top) * p[key] / 100;
                if (active && !p.gap && index === points.length - 1)
                    ctx.lineTo(px + (x - px) * lastSegment, py + (y - py) * lastSegment);
                else if (active && !p.gap)
                    ctx.lineTo(x, y);
                else {
                    ctx.moveTo(x, y);
                    if (index + 1 === points.length || points[index+1].gap || points[index+1][key] == null)
                        isolated.push([x, y]);
                }
                active = true;
                px = x;
                py = y;
            }
            ctx.stroke();
            ctx.fillStyle = colors[key];
            for (const dot of isolated) {
                ctx.beginPath(); ctx.arc(Math.max(2, Math.min(width-2,dot[0])), dot[1], grid ? 3 : 2, 0, Math.PI*2); ctx.fill();
            }
        }
    }
}
