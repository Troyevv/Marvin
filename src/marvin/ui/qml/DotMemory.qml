import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

Card {
    id: memory
    required property var events
    required property var threshold
    required property string source
    required property bool observing
    readonly property var samples: (events || []).filter(e => e.kind === "memory" && typeof e.value === "number" && e.observed_at).sort((a, b) => Date.parse(a.observed_at) - Date.parse(b.observed_at))
    readonly property var last: samples.length ? samples[samples.length - 1] : null
    readonly property color ink: last && last.value >= threshold ? Theme.amber : Theme.blue
    pad: 22
    RowLayout {
        Layout.fillWidth: true
        Glyph {
            symbol: "memory"
            color: memory.ink
        }
        Txt {
            text: qsTranslate("DotMemory", "Memory")
            strong: true
            size: 20
            Layout.fillWidth: true
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt {
            text: memory.last ? memory.last.value.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1) + " %" : "—"
            strong: true
            size: 36
            color: memory.ink
        }
        Item {
            Layout.fillWidth: true
        }
        Txt {
            text: memory.threshold != null ? qsTranslate("DotMemory", "Threshold  ") + memory.threshold + " %" : ""
            color: Theme.muted
        }
    }
    Canvas {
        id: graph
        Layout.fillWidth: true
        Layout.preferredHeight: 80
        property var points: memory.samples
        property var limit: memory.threshold
        property color lines: Theme.border
        property color signal: memory.ink
        onPointsChanged: requestPaint()
        onLimitChanged: requestPaint()
        onLinesChanged: requestPaint()
        onSignalChanged: requestPaint()
        onPaint: {
            let c = getContext("2d");
            c.reset();
            const x0 = 4, x1 = width - 4, base = height - 4, top = 5;
            if (x1 <= x0)
                return;
            const y = v => base - (base - top) * Math.max(0, Math.min(v, 100)) / 100;
            const rule = (v, tint, dash) => {
                c.beginPath();
                c.setLineDash(dash);
                c.moveTo(x0, y(v));
                c.lineTo(x1, y(v));
                c.strokeStyle = tint;
                c.lineWidth = 1;
                c.stroke();
                c.setLineDash([]);
            };
            rule(0, lines, []);
            rule(50, lines, [1, 5]);
            if (limit != null)
                rule(limit, Theme.amber, [5, 6]);
            if (!points.length)
                return;
            const t0 = Date.parse(points[0].observed_at), t1 = Date.parse(points[points.length - 1].observed_at);
            let prev = null;
            for (const p of points) {
                const t = Date.parse(p.observed_at);
                const x = t1 === t0 ? x1 : x0 + (x1 - x0) * (t - t0) / (t1 - t0);
                if (prev && t - prev.t <= 90000) {
                    c.beginPath();
                    c.moveTo(prev.x, prev.y);
                    c.lineTo(x, y(p.value));
                    c.strokeStyle = signal;
                    c.lineWidth = 2;
                    c.stroke();
                }
                c.beginPath();
                c.arc(x, y(p.value), 3, 0, Math.PI * 2);
                c.fillStyle = signal;
                c.fill();
                prev = {
                    x: x,
                    y: y(p.value),
                    t: t
                };
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        size: 14
        color: Theme.muted
        text: !memory.observing ? qsTranslate("DotMemory", "Monitoring paused") : memory.source === "degraded" ? qsTranslate("DotMemory", "Source error") : !memory.last ? qsTranslate("DotMemory", "No measurements yet") : (memory.last.freshness === "fresh" ? qsTranslate("DotMemory", "Last measurement") : qsTranslate("DotMemory", "Last known value")) + " · " + Categories.stamp(memory.last.observed_at)
    }
}
