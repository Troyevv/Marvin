import QtQuick
import QtQuick.Shapes

Item {
    id: ring
    property var value
    property string glyph: ""
    property color ink: Theme.blue
    readonly property real fraction: value == null ? 0 : Math.min(100, Math.max(0, value)) / 100
    implicitWidth: 64
    implicitHeight: 64
    Accessible.role: Accessible.Indicator
    Accessible.name: value == null ? qsTranslate("UsageRing", "Size unknown") : qsTranslate("UsageRing", "Used ") + Math.round(value) + "%"
    Shape {
        preferredRendererType: Shape.CurveRenderer
        anchors.fill: parent
        ShapePath {
            strokeColor: Theme.border
            strokeWidth: ring.glyph ? 6 : 5
            fillColor: "transparent"
            PathAngleArc {
                centerX: ring.width / 2
                centerY: ring.height / 2
                radiusX: ring.width / 2 - 4
                radiusY: ring.height / 2 - 4
                startAngle: -90
                sweepAngle: 360
            }
        }
        ShapePath {
            strokeColor: ring.ink
            strokeWidth: ring.glyph ? 6 : 5
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: ring.width / 2
                centerY: ring.height / 2
                radiusX: ring.width / 2 - 4
                radiusY: ring.height / 2 - 4
                startAngle: -90
                sweepAngle: ring.fraction * 360
                Behavior on sweepAngle {
                    NumberAnimation {
                        duration: Theme.motion(ring)
                        easing.type: Theme.easing
                    }
                }
            }
        }
    }
    Glyph {
        visible: !!ring.glyph
        anchors.centerIn: parent
        width: 32; height: 32
        symbol: ring.glyph
        color: ring.value == null ? Theme.muted : ring.ink
    }
    Txt {
        visible: !ring.glyph
        anchors.centerIn: parent
        size: 14
        strong: true
        text: ring.value == null ? "—" : Math.round(ring.value) + "%"
    }
}
