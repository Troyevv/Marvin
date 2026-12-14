import QtQuick
import QtQuick.Layouts

Card {
    id: graph
    required property var samples
    required property bool measuring
    property color ink: Theme.moduleStyle("edgpt").ink
    readonly property var last: samples.length ? samples[samples.length - 1] : null
    readonly property real span: samples.length ? Math.max(1, Math.min(60, -samples[0][0])) : 0
    readonly property real peak: samples.reduce((value, s) => Math.max(value, s[2]), 0)
    readonly property string rate: last && measuring && last[1] >= -2 ?
        last[2].toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", last[2] > 0 && last[2] < 10 ? 1 : 0) : "—"
    pad: 20
    spacing: 5
    RowLayout {
        Layout.fillWidth: true
        SectionTitle { Layout.fillWidth: true; title: qsTranslate("IngestRate", "Event ingestion"); glyph: "pulse"; ink: graph.ink }
        Txt { visible: !graph.measuring && graph.samples.length > 0; text: qsTranslate("IngestRate", "Recent readings"); size: 13; color: Theme.muted }
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 7
        Txt { text: graph.rate; size: 34; strong: true; font.letterSpacing: -1 }
        Txt { text: qsTranslate("IngestRate", "events/s"); size: 15; color: Theme.muted }
    }
    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 65
        Canvas {
            id: trace
            anchors.fill: parent
            visible: graph.samples.length > 0
            Accessible.role: Accessible.Graphic
            Accessible.name: qsTranslate("IngestRate", "Event write rate. Peak in displayed interval ") + graph.peak + qsTranslate("IngestRate", " events per second")
            property var intervals: graph.samples
            property color ink: graph.ink
            property color gridInk: Theme.border
            onIntervalsChanged: requestPaint()
            onInkChanged: requestPaint()
            onGridInkChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d");
                ctx.clearRect(0, 0, width, height);
                const floor = height - 2;
                const top = 6;
                const ceiling = Math.max(1, graph.peak);
                const x = t => Math.max(0, Math.min(width, width * (1 + t / graph.span)));
                const y = r => floor - r / ceiling * (floor - top);
                ctx.lineWidth = 1;
                ctx.strokeStyle = gridInk;
                ctx.beginPath();
                for (let i = 0; i <= 2; i++) {
                    const h = top + (floor - top) * i / 2;
                    ctx.moveTo(0, h); ctx.lineTo(width, h);
                }
                ctx.stroke();
                const fill = ctx.createLinearGradient(0, top, 0, floor);
                fill.addColorStop(0, Qt.rgba(ink.r, ink.g, ink.b, 0.38));
                fill.addColorStop(1, Qt.rgba(ink.r, ink.g, ink.b, 0.04));
                ctx.fillStyle = fill;
                ctx.strokeStyle = ink;
                ctx.lineWidth = 2;
                for (let i = 0; i < intervals.length; i++) {
                    const s = intervals[i];
                    const left = x(s[0]), right = x(s[1]), h = y(s[2]);
                    ctx.fillRect(left, h, right - left, floor - h);
                    ctx.beginPath();
                    if (i && Math.abs(intervals[i-1][1] - s[0]) < 0.003)
                        ctx.moveTo(left, y(intervals[i-1][2]));
                    else
                        ctx.moveTo(left, h);
                    ctx.lineTo(left, h); ctx.lineTo(right, h); ctx.stroke();
                }
            }
        }
        Txt {
            anchors.centerIn: parent
            visible: !trace.visible
            text: graph.measuring ? qsTranslate("IngestRate", "Waiting for readings") : qsTranslate("IngestRate", "No saved readings")
            color: Theme.muted; size: 14
        }
    }
    RowLayout {
        visible: graph.samples.length > 0
        Layout.fillWidth: true
        Txt { text: "−" + Math.ceil(graph.span) + qsTranslate("IngestRate", " s"); size: 13; color: Theme.muted; Layout.fillWidth: true }
        Txt { text: qsTranslate("IngestRate", "Peak ") + graph.peak.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", graph.peak > 0 && graph.peak < 10 ? 1 : 0) + qsTranslate("IngestRate", " events/s"); size: 13; color: Theme.muted }
    }
}
