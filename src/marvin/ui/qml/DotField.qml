import QtQuick

// Static contour engraving, not telemetry. All status marks live in the foreground.
Canvas {
    id: engraving
    property color ink: Theme.blue
    property bool angular: Theme.warm
    opacity: .155
    onInkChanged: requestPaint()
    onAngularChanged: requestPaint()
    onPaint: {
        const c = getContext("2d");
        c.reset();
        if (width === 0 || height === 0)
            return;
        const glow = c.createLinearGradient(0, 0, width, 0);
        glow.addColorStop(0, "transparent");
        glow.addColorStop(.55, ink);
        glow.addColorStop(1, ink);
        c.strokeStyle = glow;
        c.lineWidth = 1;
        const w = width, h = height;
        // Two profile silhouettes: orbital contours and sharply folded wings.
        for (let i = 0; i < 8; i++) {
            c.beginPath();
            if (angular) {
                c.moveTo(-.04 * w, h * (1.55 + i * .105));
                c.lineTo(.46 * w, h * (.18 + i * .105));
                c.lineTo(.63 * w, h * (.47 + i * .105));
                c.lineTo(1.05 * w, h * (-.31 + i * .105));
            } else {
                c.moveTo(-.05 * w, h * (1.35 + i * .10));
                c.bezierCurveTo(.29 * w, h * (1.38 + i * .10), .35 * w, h * (-.5 + i * .065), .71 * w, h * (-.09 + i * .09));
                c.bezierCurveTo(.90 * w, h * (.14 + i * .095), .96 * w, h * (-.02 + i * .1), 1.08 * w, h * (-.28 + i * .1));
            }
            c.stroke();
        }
    }
}
