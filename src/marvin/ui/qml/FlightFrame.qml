import QtQuick

Item {
    id: frame
    property real cut: 12
    property color ink: FlightTheme.ink
    property color fill: FlightTheme.surface
    property color edge: FlightTheme.edge
    property bool prominent: false
    property bool selected: false
    property bool focused: false
    property bool lit: false
    function repaint() { if (visible && width > 0 && height > 0) rim.requestPaint(); }
    onWidthChanged: repaint()
    onHeightChanged: repaint()
    onVisibleChanged: repaint()
    onInkChanged: repaint()
    onFillChanged: repaint()
    onEdgeChanged: repaint()
    onSelectedChanged: repaint()
    onFocusedChanged: repaint()
    onLitChanged: repaint()
    onProminentChanged: repaint()
    onCutChanged: repaint()
    Canvas {
        id: rim
        anchors.fill: parent
        antialiasing: true
        onPaint: {
            const c = getContext("2d"), w = width, h = height, k = Math.min(frame.cut, w / 4, h / 3);
            if (w < 1 || h < 1) return;
            c.reset();
            function outline(inset) {
                c.beginPath(); c.moveTo(k, inset); c.lineTo(w-k, inset);
                c.lineTo(w-inset, k); c.lineTo(w-inset, h-k); c.lineTo(w-k, h-inset);
                c.lineTo(k, h-inset); c.lineTo(inset, h-k); c.lineTo(inset, k); c.closePath();
            }
            outline(1);
            const g = c.createLinearGradient(0, 0, w, h);
            g.addColorStop(0, Qt.tint(frame.fill, Qt.rgba(frame.ink.r, frame.ink.g, frame.ink.b, frame.lit || frame.selected ? .19 : .07)).toString());
            g.addColorStop(.55, frame.fill.toString());
            g.addColorStop(1, Qt.tint(frame.fill, Qt.rgba(frame.ink.r, frame.ink.g, frame.ink.b, .045)).toString());
            c.fillStyle = g; c.fill();
            const edge = c.createLinearGradient(0, 0, w, h);
            edge.addColorStop(0, frame.ink.toString()); edge.addColorStop(.18, frame.edge.toString());
            edge.addColorStop(.70, frame.edge.toString()); edge.addColorStop(.96, frame.ink.toString());
            c.strokeStyle = frame.selected || frame.focused ? FlightTheme.bright.toString() : edge;
            c.lineWidth = frame.prominent || frame.focused ? 1.5 : 1;
            c.stroke();
            if (frame.prominent) {
                c.beginPath(); c.moveTo(4, k+20); c.lineTo(4, k+2); c.lineTo(k+2, 4);
                c.lineTo(Math.min(w*.22, 105), 4); c.strokeStyle = FlightTheme.bright.toString(); c.lineWidth=1; c.stroke();
                c.beginPath(); c.moveTo(w-4, h-k-20); c.lineTo(w-4,h-k-2); c.lineTo(w-k-2,h-4);
                c.lineTo(w-Math.min(w*.12,70), h-4); c.strokeStyle = frame.ink.toString(); c.stroke();
            }
            if (frame.selected) {
                c.beginPath(); c.moveTo(k+4,h-3); c.lineTo(w-k-4,h-3);
                c.strokeStyle=frame.ink.toString(); c.lineWidth=2; c.stroke();
            }
        }
    }
}
